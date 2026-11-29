// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.Map;

import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.ecore.EAttribute;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.edit.command.SetCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Properties;

/**
 * Multiplayer M3: property edits through the session's single queue. Every edit names the version of the object it was
 * based on (the change-feed seq of the object's last change, see {@link ChangeFeed#version}); if the object changed
 * since, the edit is refused with the current value instead of silently overwriting someone else's change
 * ({@link Properties#checkVersion}). The edit itself is an EMF.Edit {@link SetCommand} on the session's command stack,
 * so Capella's triggers and listeners see it like any edit from its own property views.
 */
final class PropertyOps {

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
    // a many-valued string attribute (e.g. an OpaqueExpression's bodies: guards, constraints) takes a JSON list
    boolean strings = f instanceof EAttribute && f.isMany() && f.isChangeable() && !f.isDerived() && !f.isTransient()
        && f.getEType().getInstanceClass() == String.class && in.get("value") instanceof java.util.List
        && (o.eResource() == null || !ResourceOps.readOnly(s, o));
    if (!strings && !editable(s, o, f)) {
      throw new IllegalArgumentException(featureName + " is not editable here (derived, unchangeable, containment, many-valued or read-only resource)");
    }
    Properties.checkVersion(id, featureName, base, force, () -> display(o.eGet(f)));
    Object value = strings ? stringList(featureName, (java.util.List<Object>) in.get("value"))
        : convert(s, f, in.get("value"));
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    Command cmd = SetCommand.create(domain, o, f, value);
    if (!cmd.canExecute()) {
      throw new IllegalArgumentException("Capella refused to set " + featureName + " to " + value);
    }
    long t = System.nanoTime();
    domain.getCommandStack().execute(cmd);
    DiagramOps.changes++; // names etc. are shown on diagrams: refresh them lazily
    return Properties.published(id, featureName, display(o.eGet(f)), t);
  }

  /** The value for a many-valued string attribute: strings only (a 400, not a 500 from EMF's typed list). */
  private static java.util.List<String> stringList(String featureName, java.util.List<Object> in) {
    java.util.List<String> out = new java.util.ArrayList<>();
    for (Object v : in) {
      if (!(v instanceof String)) {
        throw new IllegalArgumentException(featureName + " takes a list of strings, not " + v);
      }
      out.add((String) v);
    }
    return out;
  }

  static boolean editable(Session s, EObject o, EStructuralFeature f) {
    if (!Properties.settable(f)) {
      return false;
    }
    return o.eResource() == null || !ResourceOps.readOnly(s, o);
  }

  /** Editor kind for the UI. */
  static String kind(EStructuralFeature f) {
    return Properties.kind(f);
  }

  private static Object convert(Session s, EStructuralFeature f, Object v) {
    if (f instanceof EReference) {
      return v == null || "".equals(v) ? null : ModelTree.find(s, String.valueOf(v));
    }
    return Properties.attributeValue((EAttribute) f, v);
  }

  static String display(Object v) {
    return Properties.display(v, EcoreUtil::getID);
  }
}
