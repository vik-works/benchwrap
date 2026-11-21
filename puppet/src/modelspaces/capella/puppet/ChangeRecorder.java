// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.common.notify.Notification;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.sirius.business.api.query.DRepresentationQuery;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.viewpoint.DRepresentation;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Json;

/**
 * Feeds a Sirius session's committed transactions into the core {@link ChangeFeed}: semantic objects are those of the
 * Capella resources (ids = Capella ids), notation and Sirius objects map to the representation descriptor whose
 * picture they belong to.
 */
final class ChangeRecorder {

  private ChangeRecorder() {
  }

  static void attach(Session s, String aird) {
    ChangeFeed.attach(s, s.getTransactionalEditingDomain(), event -> record(s, aird, event.getNotifications()));
  }

  static void detach(Session s) {
    ChangeFeed.detach(s, s.getTransactionalEditingDomain());
  }

  private static void record(Session s, String aird, List<Notification> notifications) {
    if (!ChangeFeed.recording()) {
      return;
    }
    ChangeFeed.Batch b = new ChangeFeed.Batch();
    Map<EObject, String> repCache = new HashMap<>();
    for (Notification n : notifications) {
      if (n.isTouch() || !(n.getNotifier() instanceof EObject)) {
        continue;
      }
      EObject o = (EObject) n.getNotifier();
      String f = n.getFeature() instanceof EStructuralFeature ? ((EStructuralFeature) n.getFeature()).getName() : "?";
      if (isSemantic(s, o)) {
        String id = EcoreUtil.getID(o);
        if (id == null) {
          continue;
        }
        b.objects.computeIfAbsent(id, k -> new LinkedHashSet<>()).add(f);
        describe(n, o, id, f, b.details);
        Object feat = n.getFeature();
        boolean singleSet = n.getEventType() == Notification.SET && feat instanceof EStructuralFeature
            && !((EStructuralFeature) feat).isMany()
            && !(feat instanceof EReference && (((EReference) feat).isContainment() || ((EReference) feat).isContainer()));
        if (singleSet) {
          b.inverses.add(new Object[] { o, feat, n.getOldValue() });
        } else {
          b.structural = true;
        }
        if (o.eContainer() != null && EcoreUtil.getID(o.eContainer()) != null) {
          b.treeParents.add(EcoreUtil.getID(o.eContainer())); // its row (label, count) lives in the parent's level
        } else if (o.eContainer() == null) {
          b.treeParents.add(""); // a root
        }
        if (n.getFeature() instanceof EReference && ((EReference) n.getFeature()).isContainment()) {
          b.treeParents.add(id); // its children changed
        }
      } else {
        String rep = representationOf(o, repCache);
        if (rep != null) {
          b.diagrams.add(rep);
          b.structural = true; // notation changes (layouts, created views) are only undoable from the stack top
        }
      }
    }
    ChangeFeed.record(aird, b);
  }

  /** Human-readable facts for history messages: attribute sets (old -> new), contained elements added / removed. */
  private static void describe(Notification n, EObject o, String id, String f, List<Map<String, Object>> out) {
    Object feature = n.getFeature();
    if (feature instanceof org.eclipse.emf.ecore.EAttribute && !((EStructuralFeature) feature).isMany()
        && n.getEventType() == Notification.SET) {
      out.add(Json.obj("op", "set", "id", id, "name", DiagramOps.semanticName(o), "type", o.eClass().getName(),
          "feature", f, "old", text(n.getOldValue()), "new", text(n.getNewValue())));
    } else if (feature instanceof EReference && ((EReference) feature).isContainment()) {
      if (n.getEventType() == Notification.ADD && n.getNewValue() instanceof EObject) {
        EObject c = (EObject) n.getNewValue();
        out.add(Json.obj("op", "add", "id", EcoreUtil.getID(c), "name", DiagramOps.semanticName(c), "type",
            c.eClass().getName(), "parent", id, "parentName", DiagramOps.semanticName(o), "feature", f));
      } else if (n.getEventType() == Notification.REMOVE && n.getOldValue() instanceof EObject) {
        EObject c = (EObject) n.getOldValue();
        out.add(Json.obj("op", "remove", "id", EcoreUtil.getID(c), "name", DiagramOps.semanticName(c), "type",
            c.eClass().getName(), "parent", id, "parentName", DiagramOps.semanticName(o), "feature", f));
      }
    }
  }

  private static String text(Object v) {
    return ChangeFeed.text(v, DiagramOps::semanticName);
  }

  private static boolean isSemantic(Session s, EObject o) {
    if (o instanceof View || o instanceof DRepresentation || o instanceof DRepresentationDescriptor) {
      return false;
    }
    Resource r = o.eResource();
    if (r == null) {
      return EcoreUtil.getID(o) != null && !(o.eClass().getEPackage().getNsURI().contains("sirius"));
    }
    String ext = r.getURI().fileExtension();
    return ext != null && (ext.equals("capella") || ext.equals("capellafragment") || ext.equals("melodymodeller")
        || s.getSemanticResources().contains(r));
  }

  /** The descriptor uid of the representation an aird object belongs to (GMF view or Sirius diagram element). */
  private static String representationOf(EObject o, Map<EObject, String> cache) {
    for (EObject p = o; p != null; p = p.eContainer()) {
      if (p instanceof DRepresentationDescriptor) {
        return ((DRepresentationDescriptor) p).getUid();
      }
      EObject rep = p instanceof Diagram ? ((Diagram) p).getElement() : p instanceof DRepresentation ? p : null;
      if (rep instanceof DRepresentation) {
        return cache.computeIfAbsent(rep, r -> {
          DRepresentationDescriptor d = new DRepresentationQuery((DRepresentation) r).getRepresentationDescriptor();
          return d == null ? null : d.getUid();
        });
      }
    }
    return null;
  }
}
