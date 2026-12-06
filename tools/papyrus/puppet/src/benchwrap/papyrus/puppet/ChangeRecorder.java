// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.emf.common.notify.Notification;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.uml2.uml.Element;
import org.eclipse.uml2.uml.util.UMLUtil;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * Feeds an open Papyrus model's committed transactions into the core {@link ChangeFeed} (core/docs/puppet-api.md §2.5),
 * whose entries here also carry {@code model} and the stable {@code op}.
 * <p>
 * Papyrus specifics: "semantic" = objects of the {@code .uml} resources (and anything else that is not notation or
 * the sash model); stereotype applications (SysML's Block, Requirement, ...) are reported as their base element, so a
 * change to a Requirement's text is a change of that Requirement. Notation objects map to the diagram that contains
 * them (diagram uid = the GMF Diagram's xmi:id).
 */
final class ChangeRecorder {

  private ChangeRecorder() {
  }

  /** The stable operation name for a route (core/docs/puppet-api.md §4: consumers should branch on this, not on paths). */
  static String op(String route) {
    if (route == null) {
      return "external";
    }
    switch (route) {
    case "/undoMine":
      return "undo";
    case "/diagram":
      return "createDiagram";
    default:
      return route.startsWith("/") ? route.substring(1) : route;
    }
  }

  static void attach(ModelService.Session s) {
    ChangeFeed.attach(s, s.domain, event -> {
      if (Boolean.getBoolean("puppet.debugTx") || event.getTransaction() != null && Boolean.TRUE.equals(event.getTransaction().getOptions().get(
          org.eclipse.emf.transaction.Transaction.OPTION_UNPROTECTED))) {
        StringBuilder sb = new StringBuilder();
        for (Notification n : event.getNotifications()) {
          sb.append(' ').append(n.getNotifier() instanceof EObject ? ((EObject) n.getNotifier()).eClass().getName()
              : String.valueOf(n.getNotifier())).append('.').append(n.getFeature() instanceof EStructuralFeature
                  ? ((EStructuralFeature) n.getFeature()).getName() : "?").append('/').append(n.getEventType());
        }
        PuppetApplication.log("tx " + (event.getTransaction() == null ? null : event.getTransaction().getOptions()) + " during " + (Ui.currentTag == null ? null : Ui.currentTag[0])
            + ":" + sb);
      }
      record(s, event.getNotifications());
    });
  }

  static void detach(ModelService.Session s) {
    ChangeFeed.detach(s, s.domain);
  }

  /** A stereotype application stands for its base element. */
  static EObject base(EObject o) {
    if (o != null && !(o instanceof Element) && !(o instanceof View)) {
      Element b = UMLUtil.getBaseElement(o);
      if (b != null) {
        return b;
      }
      for (EObject c = o.eContainer(); c != null; c = c.eContainer()) {
        if (c instanceof Element) {
          return c; // annotations and their entries belong to their element
        }
      }
    }
    return o;
  }

  private static void record(ModelService.Session s, List<Notification> notifications) {
    if (!ChangeFeed.recording()) {
      return;
    }
    ChangeFeed.Batch batch = new ChangeFeed.Batch();
    Map<String, Set<String>> objects = batch.objects;
    Set<String> treeParents = batch.treeParents;
    Set<String> diagrams = batch.diagrams;
    List<Map<String, Object>> details = batch.details;
    List<Object[]> inverses = batch.inverses;
    boolean[] structural = { false };
    for (Notification n : notifications) {
      if (n.isTouch()) {
        continue;
      }
      if (n.getNotifier() instanceof Resource) {
        // a diagram added to / removed from a notation resource (diagram creation and deletion)
        for (Object v : new Object[] { n.getNewValue(), n.getOldValue() }) {
          if (v instanceof Diagram) {
            String d = ModelService.id((Diagram) v);
            if (d != null) {
              diagrams.add(d);
              structural[0] = true;
              EObject owner = org.eclipse.papyrus.infra.gmfdiag.common.utils.DiagramUtils.getOwner((Diagram) v);
              if (owner != null && ModelService.id(owner) != null) {
                treeParents.add(ModelService.id(owner)); // diagrams hang under their owner in the tree
              }
            }
          }
        }
        continue;
      }
      if (!(n.getNotifier() instanceof EObject)) {
        continue;
      }
      EObject raw = (EObject) n.getNotifier();
      if (!(n.getFeature() instanceof EStructuralFeature)) {
        continue; // UML's cache adapters and the like
      }
      String f = ((EStructuralFeature) n.getFeature()).getName();
      if (isSemantic(raw)) {
        EObject o = base(raw);
        if (o == raw && !(raw instanceof Element) && f.startsWith("base_")) {
          // a stereotype application losing its base (element deleted, stereotype unapplied): report the element
          Object b = n.getOldValue() instanceof Element ? n.getOldValue() : n.getNewValue();
          if (b instanceof Element) {
            o = (Element) b;
          }
        }
        String id = ModelService.id(o);
        if (id == null) {
          continue;
        }
        if (raw != o && !(raw instanceof Element) && UMLUtil.getStereotype(raw) == null && !f.startsWith("base_")) {
          f = "eAnnotations"; // something inside an annotation of o
        } else if (raw != o) {
          if (f.startsWith("base_")) { // a stereotype being applied or unapplied: structure of its element
            structural[0] = true;
            objects.computeIfAbsent(id, k -> new LinkedHashSet<>());
            continue;
          }
          // a stereotype attribute, named as /object lists it ("Requirement::text")
          org.eclipse.uml2.uml.Stereotype st = UMLUtil.getStereotype(raw);
          f = (st == null ? raw.eClass().getName() : st.getName()) + "::" + f;
        }
        objects.computeIfAbsent(id, k -> new LinkedHashSet<>()).add(f);
        textOwner(o, objects);
        if (raw == o || UMLUtil.getStereotype(raw) != null) {
          describe(n, o, id, f, details);
        }
        Object feat = n.getFeature();
        boolean singleSet = n.getEventType() == Notification.SET && feat instanceof EStructuralFeature
            && !((EStructuralFeature) feat).isMany()
            && !(feat instanceof EReference && (((EReference) feat).isContainment() || ((EReference) feat).isContainer()))
            && !(raw != o && f.startsWith("base_")); // a stereotype application's base link is structure
        if (singleSet) {
          inverses.add(new Object[] { raw, feat, n.getOldValue() });
        } else {
          structural[0] = true;
        }
        EObject container = o.eContainer();
        if (container != null && ModelService.id(container) != null) {
          treeParents.add(ModelService.id(container));
        } else if (container == null && o.eResource() != null && o instanceof Element) {
          treeParents.add("");
        }
        if (raw == o && n.getFeature() instanceof EReference && ((EReference) n.getFeature()).isContainment()) {
          treeParents.add(id);
        }
      } else {
        String rep = representationOf(raw);
        if (rep != null) {
          diagrams.add(rep);
          structural[0] = true;
        }
      }
    }
    batch.structural = structural[0];
    ChangeFeed.record(s.di, batch);
  }

  /**
   * A change inside a state machine Transition's or State's own texts (its guard and specification, effect, triggers,
   * entry/do/exit behaviours, their annotations) is also a change of that Transition or State: its label shows them,
   * and its version must move. Reported under the feature holding the part ("ownedRule", "effect", "trigger", ...).
   * Not across regions: a substate's change is no change of the state that contains it.
   */
  private static void textOwner(EObject o, Map<String, Set<String>> objects) {
    EObject child = o;
    for (EObject c = o.eContainer(); c != null; child = c, c = c.eContainer()) {
      if (c instanceof org.eclipse.uml2.uml.Region || c instanceof org.eclipse.uml2.uml.Package) {
        return;
      }
      if (c instanceof org.eclipse.uml2.uml.Transition || c instanceof org.eclipse.uml2.uml.State) {
        String id = ModelService.id(c);
        if (id != null && child.eContainingFeature() != null) {
          objects.computeIfAbsent(id, k -> new LinkedHashSet<>()).add(child.eContainingFeature().getName());
        }
        return;
      }
    }
  }

  private static void describe(Notification n, EObject o, String id, String f, List<Map<String, Object>> out) {
    Object feature = n.getFeature();
    if (feature instanceof org.eclipse.emf.ecore.EAttribute && !((EStructuralFeature) feature).isMany()
        && n.getEventType() == Notification.SET) {
      out.add(Json.obj("op", "set", "id", id, "name", ModelService.name(o), "type", ModelService.typeName(o),
          "feature", f, "old", text(n.getOldValue()), "new", text(n.getNewValue())));
    } else if (feature instanceof EReference && ((EReference) feature).isContainment()
        && (n.getNewValue() instanceof Element || n.getOldValue() instanceof Element)) {
      if (n.getEventType() == Notification.ADD && n.getNewValue() instanceof EObject) {
        EObject c = (EObject) n.getNewValue();
        out.add(Json.obj("op", "add", "id", ModelService.id(c), "name", ModelService.name(c), "type",
            ModelService.typeName(c), "parent", id, "parentName", ModelService.name(o), "feature", f));
      } else if (n.getEventType() == Notification.REMOVE && n.getOldValue() instanceof EObject) {
        EObject c = (EObject) n.getOldValue();
        out.add(Json.obj("op", "remove", "id", ModelService.id(c), "name", ModelService.name(c), "type",
            ModelService.typeName(c), "parent", id, "parentName", ModelService.name(o), "feature", f));
      }
    }
  }

  private static String text(Object v) {
    return ChangeFeed.text(v, ModelService::name);
  }

  /** Semantic = not notation, not the sash model (.di), not Papyrus' own bookkeeping. */
  static boolean isSemantic(EObject o) {
    if (o instanceof View || o.eClass().getEPackage() == org.eclipse.gmf.runtime.notation.NotationPackage.eINSTANCE) {
      return false;
    }
    String ns = o.eClass().getEPackage().getNsURI();
    if (ns != null && (ns.contains("papyrus") && ns.contains("sashdi") || ns.contains("gmfdiag")
        || ns.contains("/infra/core/sashwindows"))) {
      return false;
    }
    Resource r = o.eResource();
    if (r == null) {
      return ModelService.id(o) != null;
    }
    String ext = r.getURI().fileExtension();
    return ext == null || !(ext.equals("notation") || ext.equals("di") || ext.equals("aird"));
  }

  /** The uid of the diagram a notation object belongs to. */
  private static String representationOf(EObject o) {
    for (EObject p = o; p != null; p = p.eContainer()) {
      if (p instanceof Diagram) {
        return ModelService.id(p);
      }
    }
    return null;
  }
}
