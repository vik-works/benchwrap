// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.Map;

import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.ecore.EAttribute;
import org.eclipse.emf.ecore.EDataType;
import org.eclipse.emf.ecore.EEnum;
import org.eclipse.emf.ecore.EEnumLiteral;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.edit.command.SetCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;

/**
 * Multiplayer M3: property edits through the session's single queue. Every edit names the version of the object it was
 * based on (the change-feed seq of the object's last change, see {@link ChangeFeed#version}); if the object changed
 * since, the edit is refused with the current value instead of silently overwriting someone else's change. The edit
 * itself is an EMF.Edit {@link SetCommand} on the session's command stack, so Capella's triggers and listeners see it
 * like any edit from its own property views.
 */
final class PropertyOps {

  /** 409: the object changed after the client loaded it. */
  static final class Conflict extends RuntimeException {
    private static final long serialVersionUID = 1L;
    final Map<String, Object> data;

    Conflict(Map<String, Object> data) {
      super("conflict: " + data);
      this.data = data;
    }
  }

  private PropertyOps() {
  }

  @SuppressWarnings("unchecked")
  static Object set(String aird, String body) {
    Session s = ModelService.session(aird);
    Map<String, Object> in = (Map<String, Object>) Json.parse(body);
    String id = (String) in.get("id");
    String featureName = (String) in.get("feature");
    long base = in.get("baseVersion") instanceof Number ? ((Number) in.get("baseVersion")).longValue() : -1;
    boolean force = Boolean.TRUE.equals(in.get("force"));
    EObject o = ModelTree.find(s, id);
    ResourceOps.checkWritable(s, o, false); // 403 before anything else, so clients learn why
    EStructuralFeature f = o.eClass().getEStructuralFeature(featureName);
    if (f == null) {
      throw new IllegalArgumentException(o.eClass().getName() + " has no feature " + featureName);
    }
    if (!editable(s, o, f)) {
      throw new IllegalArgumentException(featureName + " is not editable here (derived, unchangeable, containment, many-valued or read-only resource)");
    }
    long current = ChangeFeed.version(id);
    if (!force && current > base) {
      ChangeFeed.Entry last = ChangeFeed.lastChange(id);
      throw new Conflict(Json.obj("id", id, "feature", featureName, "baseVersion", base, "version", current, "value",
          display(o.eGet(f)), "by", last == null ? null : last.user, "route", last == null ? null : last.route));
    }
    Object value = convert(s, f, in.get("value"));
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    Command cmd = SetCommand.create(domain, o, f, value);
    if (!cmd.canExecute()) {
      throw new IllegalArgumentException("Capella refused to set " + featureName + " to " + value);
    }
    long t = System.nanoTime();
    domain.getCommandStack().execute(cmd);
    DiagramOps.changes++; // names etc. are shown on diagrams: refresh them lazily
    ChangeFeed.annotateTarget(id);
    ChangeFeed.flush(); // publish now, so the version below is the one this edit produced
    return Json.obj("id", id, "feature", featureName, "value", display(o.eGet(f)), "version", ChangeFeed.version(id),
        "ms", (System.nanoTime() - t) / 1_000_000, "interactions", Ui.drainEvents());
  }

  static boolean editable(Session s, EObject o, EStructuralFeature f) {
    if (f.isDerived() || !f.isChangeable() || f.isMany() || f.isTransient()
        || f instanceof EAttribute && ((EAttribute) f).isID()) {
      return false;
    }
    if (f instanceof EReference && (((EReference) f).isContainment() || ((EReference) f).isContainer())) {
      return false;
    }
    return o.eResource() == null || !ResourceOps.readOnly(s, o);
  }

  /** Editor kind for the UI. */
  static String kind(EStructuralFeature f) {
    if (f instanceof EReference) {
      return "reference";
    }
    EDataType t = ((EAttribute) f).getEAttributeType();
    if (t instanceof EEnum) {
      return "enum";
    }
    Class<?> c = t.getInstanceClass();
    if (c == String.class) {
      return "string";
    }
    if (c == boolean.class || c == Boolean.class) {
      return "boolean";
    }
    if (c == int.class || c == Integer.class || c == long.class || c == Long.class || c == short.class) {
      return "integer";
    }
    if (c == double.class || c == Double.class || c == float.class || c == Float.class) {
      return "number";
    }
    return "other";
  }

  private static Object convert(Session s, EStructuralFeature f, Object v) {
    if (f instanceof EReference) {
      return v == null || "".equals(v) ? null : ModelTree.find(s, String.valueOf(v));
    }
    EDataType t = ((EAttribute) f).getEAttributeType();
    if (v == null) {
      return null;
    }
    if (t instanceof EEnum) {
      EEnumLiteral l = ((EEnum) t).getEEnumLiteral(String.valueOf(v));
      if (l == null) {
        throw new IllegalArgumentException("no literal " + v + " in " + t.getName());
      }
      return l.getInstance();
    }
    // strings, numbers and booleans: EMF's own factory parses the literal (what the XMI loader does)
    return EcoreUtil.createFromString(t, String.valueOf(v));
  }

  static String display(Object v) {
    if (v instanceof EObject) {
      return EcoreUtil.getID((EObject) v);
    }
    return v == null ? null : String.valueOf(v);
  }
}
