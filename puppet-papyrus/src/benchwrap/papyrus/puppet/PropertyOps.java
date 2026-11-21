// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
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
import org.eclipse.gmf.runtime.common.core.command.ICommand;
import org.eclipse.gmf.runtime.emf.type.core.requests.SetRequest;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.papyrus.infra.emf.gmf.command.GMFtoEMFCommandWrapper;
import org.eclipse.papyrus.infra.services.edit.service.ElementEditServiceUtils;
import org.eclipse.papyrus.infra.services.edit.service.IElementEditService;
import org.eclipse.uml2.uml.Element;
import org.eclipse.uml2.uml.Stereotype;

/**
 * /object and /set in the Capella puppet's shapes (PropertyOps + ModelTree.object there): reflective EMF properties,
 * a {@code version} per object (the change-feed seq of its last change) and the 409 check on {@code /set}.
 * <p>
 * Papyrus/UML additions: the attributes of applied stereotypes (SysML's Requirement {@code id}/{@code text}, Block
 * flags, ...) are listed as {@code "<Stereotype>::<attribute>"} with a {@code stereotype} field, and {@code /set}
 * accepts that name. Edits go through Papyrus' edit service ({@link SetRequest}, so element-type advice runs), with
 * EMF.Edit's {@link SetCommand} as the fallback for objects without one (stereotype applications).
 */
final class PropertyOps {

  private static final int MAX_REF_TARGETS = 50;
  private static final int MAX_VALUE = 2000;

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

  // ---------------------------------------------------------------- /object

  @SuppressWarnings("unchecked")
  static Object object(String di, String id) {
    ModelService.Session s = ModelService.session(di);
    EObject o = ModelService.find(s, id);
    if (o instanceof Diagram) {
      return diagramObject(s, (Diagram) o);
    }
    List<Object> path = new ArrayList<>();
    for (EObject p = o; p != null; p = p.eContainer()) {
      path.add(0, ModelService.ref(s, p));
    }
    List<Object> attributes = new ArrayList<>();
    attributes(s, o, o, null, attributes);
    if (o instanceof Element) {
      for (EObject app : ((Element) o).getStereotypeApplications()) {
        Stereotype st = org.eclipse.uml2.uml.util.UMLUtil.getStereotype(app);
        attributes(s, o, app, st == null ? app.eClass().getName() : st.getName(), attributes);
      }
    }
    List<Object> references = new ArrayList<>();
    for (EReference r : o.eClass().getEAllReferences()) {
      if (r.isContainment() || r.isContainer() || r.isTransient() && !r.isDerived()) {
        continue;
      }
      Object v;
      try {
        v = o.eGet(r, true);
      } catch (RuntimeException e) {
        continue;
      }
      List<Object> targets = new ArrayList<>();
      int count = 0;
      if (r.isMany()) {
        for (Object t : (Collection<Object>) v) {
          if (t instanceof EObject) {
            if (count < MAX_REF_TARGETS) {
              targets.add(ModelService.ref(s, (EObject) t));
            }
            count++;
          }
        }
      } else if (v instanceof EObject) {
        targets.add(ModelService.ref(s, (EObject) v));
        count = 1;
      }
      if (count > 0) {
        references.add(Json.obj("name", r.getName(), "derived", r.isDerived(), "many", r.isMany(), "count", count,
            "targets", targets));
      }
    }
    List<Object> reps = new ArrayList<>();
    for (Diagram d : ModelService.ownedDiagrams(s, o)) {
      reps.add(Json.obj("id", ModelService.id(d), "name", d.getName(), "type", ModelService.kindName(d), "icon",
          Icons.key(s, d)));
    }
    EStructuralFeature f = o.eContainingFeature();
    return Json.obj("id", id, "version", ChangeFeed.version(id), "name", ModelService.name(o), "type",
        ModelService.typeName(o), "icon", Icons.key(s, o), "package", o.eClass().getEPackage().getName(),
        "containingFeature", f == null ? null : f.getName(), "path", path, "attributes", attributes, "references",
        references, "representations", reps, "links", Map.of(), "treePath",
        Json.obj("steps", path, "complete", true), "childCount",
        ModelService.children(o).size() + ModelService.ownedDiagrams(s, o).size(), "metaclass",
        o.eClass().getName(), "stereotypes", ModelService.stereotypes(o), "resource", ResourceOps.uri(o), "readOnly",
        ResourceOps.readOnly(s, o));
  }

  /** A diagram selected in the tree: its name and kind, so the properties view has something to show. */
  private static Object diagramObject(ModelService.Session s, Diagram d) {
    String id = ModelService.id(d);
    List<Object> attributes = new ArrayList<>();
    attributes.add(Json.obj("name", "name", "value", d.getName(), "type", "EString", "kind", "string", "editable",
        true));
    List<Object> refs = new ArrayList<>();
    if (d.getElement() != null) {
      refs.add(Json.obj("name", "element", "derived", false, "many", false, "count", 1, "targets",
          List.of(ModelService.ref(s, d.getElement()))));
    }
    return Json.obj("id", id, "version", ChangeFeed.version(id), "name", d.getName(), "type",
        ModelService.kindName(d), "icon", Icons.key(s, d), "package", "notation", "containingFeature", null, "path",
        List.of(ModelService.repItem(s, d)), "attributes", attributes, "references", refs, "representations",
        List.of(), "links", Map.of(), "treePath", Json.obj("steps", List.of(), "complete", false), "childCount", 0,
        "resource", ResourceOps.uri(d), "readOnly", ResourceOps.readOnly(s, d));
  }

  private static void attributes(ModelService.Session s, EObject owner, EObject o, String stereotype, List<Object> out) {
    for (EAttribute a : o.eClass().getEAllAttributes()) {
      if (a.isDerived() && !"name".equals(a.getName())) {
        continue;
      }
      Object v = o.eGet(a);
      if (a.isMany()) {
        v = String.valueOf(v);
      }
      String sv = v == null ? null : String.valueOf(v);
      if (sv != null && sv.length() > MAX_VALUE) {
        sv = sv.substring(0, MAX_VALUE) + "…";
      }
      Map<String, Object> am = Json.obj("name", stereotype == null ? a.getName() : stereotype + "::" + a.getName(),
          "value", sv, "type", a.getEAttributeType().getName(), "kind", kind(a), "editable", editable(s, o, a));
      if (a.getEAttributeType() instanceof EEnum) {
        List<String> lits = new ArrayList<>();
        for (EEnumLiteral l : ((EEnum) a.getEAttributeType()).getELiterals()) {
          lits.add(l.getName());
        }
        am.put("literals", lits);
      }
      if (stereotype != null) {
        am.put("stereotype", stereotype);
      }
      out.add(am);
    }
  }

  // ---------------------------------------------------------------- /set

  @SuppressWarnings("unchecked")
  static Object set(String di, String body) {
    ModelService.Session s = ModelService.session(di);
    Map<String, Object> in = (Map<String, Object>) Json.parse(body);
    String id = (String) in.get("id");
    String featureName = (String) in.get("feature");
    if (id == null || featureName == null) {
      throw new IllegalArgumentException("body needs id and feature");
    }
    long base = in.get("baseVersion") instanceof Number ? ((Number) in.get("baseVersion")).longValue() : -1;
    boolean force = Boolean.TRUE.equals(in.get("force"));
    EObject element = ModelService.find(s, id);
    EObject o = element;
    String fname = featureName;
    int sep = featureName.indexOf("::");
    if (sep > 0 && element instanceof Element) { // "<Stereotype>::<attribute>" on a stereotype application
      String stName = featureName.substring(0, sep);
      fname = featureName.substring(sep + 2);
      o = null;
      for (EObject app : ((Element) element).getStereotypeApplications()) {
        Stereotype st = org.eclipse.uml2.uml.util.UMLUtil.getStereotype(app);
        if (st != null && (stName.equals(st.getName()) || stName.equals(st.getQualifiedName()))
            || stName.equals(app.eClass().getName())) {
          o = app;
        }
      }
      if (o == null) {
        throw new IllegalArgumentException(id + " has no stereotype " + stName);
      }
    }
    EStructuralFeature f = o.eClass().getEStructuralFeature(fname);
    if (f == null) {
      throw new IllegalArgumentException(o.eClass().getName() + " has no feature " + fname);
    }
    ResourceOps.guard(s, element, "set " + featureName + " of"); // 403 before anything else: an import, profile, library
    if (!editable(s, o, f)) {
      throw new IllegalArgumentException(featureName
          + " is not editable here (derived, unchangeable, containment, many-valued or read-only resource)");
    }
    long current = ChangeFeed.version(id);
    if (!force && current > base) {
      ChangeFeed.Entry last = ChangeFeed.lastChange(id);
      throw new Conflict(Json.obj("id", id, "feature", featureName, "baseVersion", base, "version", current, "value",
          display(o.eGet(f)), "by", last == null ? null : last.user, "route", last == null ? null : last.route));
    }
    Object value = convert(s, f, in.get("value"));
    long t = System.nanoTime();
    Command cmd = null;
    IElementEditService svc = o instanceof Element ? ElementEditServiceUtils.getCommandProvider(o) : null;
    if (svc != null) {
      ICommand c = svc.getEditCommand(new SetRequest(s.domain, o, f, value));
      if (c != null && c.canExecute()) {
        cmd = GMFtoEMFCommandWrapper.wrap(c);
      }
    }
    if (cmd == null) {
      cmd = SetCommand.create(s.domain, o, f, value);
    }
    if (!cmd.canExecute()) {
      throw new IllegalArgumentException("Papyrus refused to set " + featureName + " to " + value);
    }
    s.stack().execute(cmd);
    ChangeFeed.annotateTarget(id);
    ChangeFeed.flush(); // publish now, so the version below is the one this edit produced
    return Json.obj("id", id, "feature", featureName, "value", display(o.eGet(f)), "version", ChangeFeed.version(id),
        "ms", (System.nanoTime() - t) / 1_000_000, "interactions", Ui.drainEvents());
  }

  static boolean editable(ModelService.Session s, EObject o, EStructuralFeature f) {
    if (f.isDerived() || !f.isChangeable() || f.isMany() || f.isTransient()
        || f instanceof EAttribute && ((EAttribute) f).isID()) {
      return false;
    }
    if (f instanceof EReference && (((EReference) f).isContainment() || ((EReference) f).isContainer())) {
      return false;
    }
    if (f.getName().startsWith("base_") && !(o instanceof Element)) {
      return false; // a stereotype application's link to its element
    }
    return o.eResource() == null || !s.domain.isReadOnly(o.eResource());
  }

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

  private static Object convert(ModelService.Session s, EStructuralFeature f, Object v) {
    if (f instanceof EReference) {
      return v == null || "".equals(v) ? null : ModelService.find(s, String.valueOf(v));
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
    String sv = String.valueOf(v);
    if (v instanceof Double && ((Double) v) == Math.rint((Double) v) && t.getInstanceClass() != null
        && !(t.getInstanceClass() == double.class || t.getInstanceClass() == Double.class
            || t.getInstanceClass() == float.class || t.getInstanceClass() == Float.class)) {
      sv = String.valueOf(((Double) v).longValue()); // JSON numbers arrive as doubles; "3.0" is no integer literal
    }
    return EcoreUtil.createFromString(t, sv);
  }

  static String display(Object v) {
    if (v instanceof EObject) {
      return ModelService.id((EObject) v);
    }
    return v == null ? null : String.valueOf(v);
  }
}
