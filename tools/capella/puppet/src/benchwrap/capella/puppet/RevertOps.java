// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.core.runtime.OperationCanceledException;
import org.eclipse.emf.common.util.TreeIterator;
import org.eclipse.emf.diffmerge.diffdata.impl.EComparisonImpl;
import org.eclipse.emf.diffmerge.generic.api.Role;
import org.eclipse.emf.diffmerge.generic.api.diff.IDifference;
import org.eclipse.emf.diffmerge.generic.api.diff.IElementPresence;
import org.eclipse.emf.diffmerge.generic.api.diff.IElementRelativeDifference;
import org.eclipse.emf.diffmerge.generic.api.diff.IMergeableDifference;
import org.eclipse.emf.diffmerge.generic.api.diff.IPresenceDifference;
import org.eclipse.emf.diffmerge.generic.api.diff.IReferenceValuePresence;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;
import org.eclipse.sirius.viewpoint.DSemanticDecorator;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Json;

/**
 * Undo of a historian commit that the live change feed no longer knows (made before the puppet process started, e.g.
 * on a resumed copy). The backend picks the commit and checks that nothing it touched was changed since; here the
 * inverse is applied through the live session as ONE operation (route {@code /undoCommit}, attributed to the user,
 * committed by the historian with a {@code Reverts:} trailer):
 * <p>
 * 3-way comparison with Capella's own diff/merge policies: target = the live model, reference = the semantic file
 * before the commit, ancestor = the semantic file after it. The differences that come from the reference side are
 * exactly the inverse of the commit. They are merged only if
 * <ul>
 * <li>none of them conflicts with the live model (someone changed the same feature since),</li>
 * <li>none needs or implies a difference that is not part of the inverse (e.g. bringing back an element someone
 * deleted since, or dropping a reference someone made since),</li>
 * <li>no element the inverse deletes is still used from outside (a diagram, a representation, any reference that
 * the inverse does not take away itself).</li>
 * </ul>
 * Anything else is refused with the reason, and the model stays as it is. {@code expectSeq} is the change-feed seq
 * the backend's checks saw: a change since then (on the single UI thread, so nothing slips in) refuses as well. Semantic model only: diagram layout is not
 * restored here (the backend refuses commits that changed it).
 */
final class RevertOps {

  private RevertOps() {
  }

  private static Map<String, Object> refuse(String reason, Object details) {
    return Json.obj("undone", false, "reason", reason, "details", details);
  }

  @SuppressWarnings("unchecked")
  static Object revert(String aird, String beforePath, String afterPath, List<String> commits, String subject,
      long expectSeq) {
    Session s = ModelService.session(aird);
    long t = System.nanoTime();
    if (expectSeq >= 0 && ChangeFeed.currentSeq() != expectSeq) {
      // the backend checked the history up to expectSeq: anything since may touch the same elements
      return refuse("the model changed meanwhile: try again", null);
    }
    EComparisonImpl c = ImportOps.compute(s, beforePath, afterPath);
    List<IDifference<EObject>> inverse = new ArrayList<>();
    Set<IDifference<EObject>> inverseSet = Collections.newSetFromMap(new IdentityHashMap<>());
    List<Object> shown = new ArrayList<>();
    List<Object> conflicts = new ArrayList<>();
    for (IDifference<EObject> d : c.getRemainingDifferences()) {
      if (!(d instanceof IPresenceDifference) || !ImportOps.fromIncoming(d)) {
        continue; // changed in the live model since (by anyone): never touched by this undo
      }
      inverse.add(d);
      inverseSet.add(d);
      Map<String, Object> desc = ImportOps.describe(d, ((IPresenceDifference<EObject>) d).getPresenceRole());
      if (d.isConflicting()) {
        conflicts.add(desc != null ? desc : String.valueOf(d));
      }
      if (desc != null && shown.size() < 50) {
        shown.add(desc);
      }
    }
    if (inverse.isEmpty()) {
      return refuse("nothing to take back: the model already is as it was before this change", null);
    }
    if (!conflicts.isEmpty()) {
      return refuse("changed since in the same place (a conflict with the live model)", conflicts);
    }
    // the merge must stay inside the inverse: what it requires or implies has to be part of it
    List<Object> outside = new ArrayList<>();
    for (IDifference<EObject> d : inverse) {
      if (!(d instanceof IMergeableDifference)) {
        continue;
      }
      IMergeableDifference<EObject> m = (IMergeableDifference<EObject>) d;
      List<IMergeableDifference<EObject>> deps = new ArrayList<>(m.getRequiresDependencies(Role.TARGET));
      deps.addAll(m.getImpliesDependencies(Role.TARGET));
      for (IMergeableDifference<EObject> dep : deps) {
        if (!inverseSet.contains(dep) && !dep.isMerged() && outside.size() < 20) {
          Map<String, Object> desc = dep instanceof IPresenceDifference
              ? ImportOps.describe(dep, ((IPresenceDifference<EObject>) dep).getPresenceRole()) : null;
          outside.add(desc != null ? desc : String.valueOf(dep));
        }
      }
    }
    if (!outside.isEmpty()) {
      return refuse("it would also take back changes made since", outside);
    }
    List<Object> users = usersOfRemoved(s, inverse);
    if (!users.isEmpty()) {
      return refuse("what it created is used since (" + users.get(0) + (users.size() > 1 ? ", …" : "") + ")", users);
    }
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    int[] merged = { 0 };
    String[] escaped = { null };
    domain.getCommandStack().execute(new RecordingCommand(domain, "undo " + subject) {
      @Override
      protected void doExecute() {
        Collection<IDifference<EObject>> done = c.merge(inverse, Role.TARGET, true, new NullProgressMonitor());
        for (IDifference<EObject> d : done) {
          if (!inverseSet.contains(d)) {
            escaped[0] = String.valueOf(d);
            throw new OperationCanceledException("the merge left the inverse"); // rolls the transaction back
          }
        }
        merged[0] = done.size();
      }
    });
    if (escaped[0] != null || merged[0] == 0) {
      return refuse(escaped[0] != null ? "the merge would have changed more than this change (rolled back)"
          : "Capella merged nothing (rolled back)", escaped[0]);
    }
    DiagramOps.changes++;
    ChangeFeed.annotate("reverts", new ArrayList<>(commits));
    ChangeFeed.annotate("summary", subject); // the history says "Undo: <what was undone>", not the merge's facts
    ChangeFeed.flush();
    return Json.obj("undone", true, "how", "history", "merged", merged[0], "differences", shown, "seq",
        ChangeFeed.currentSeq(), "ms", (System.nanoTime() - t) / 1_000_000);
  }

  /**
   * Elements the inverse deletes (those the commit created) that are still referenced from outside what the inverse
   * deletes or unlinks itself: a diagram element or representation showing them, a reference made since. Every
   * loaded resource of the session is scanned (the semantic model and the .aird).
   */
  @SuppressWarnings("unchecked")
  private static List<Object> usersOfRemoved(Session s, List<IDifference<EObject>> inverse) {
    Set<EObject> removed = Collections.newSetFromMap(new IdentityHashMap<>());
    for (IDifference<EObject> d : inverse) {
      if (d instanceof IElementPresence && ((IPresenceDifference<EObject>) d).getPresenceRole() == Role.TARGET) {
        EObject e = ((IElementPresence<EObject>) d).getElement();
        removed.add(e);
        e.eAllContents().forEachRemaining(removed::add);
      }
    }
    List<Object> users = new ArrayList<>();
    if (removed.isEmpty()) {
      return users;
    }
    // references the inverse itself takes away: holder -> (feature, value)
    Map<EObject, List<Object[]>> unlinked = new IdentityHashMap<>();
    for (IDifference<EObject> d : inverse) {
      if (d instanceof IReferenceValuePresence && d instanceof IElementRelativeDifference
          && ((IPresenceDifference<EObject>) d).getPresenceRole() == Role.TARGET) {
        IReferenceValuePresence<EObject> rv = (IReferenceValuePresence<EObject>) d;
        EObject holder = ((IElementRelativeDifference<EObject>) d).getElementMatch().get(Role.TARGET);
        if (holder != null) {
          unlinked.computeIfAbsent(holder, k -> new ArrayList<>()).add(new Object[] { rv.getFeature(), rv.getValue() });
        }
      }
    }
    for (Resource r : new ArrayList<>(s.getTransactionalEditingDomain().getResourceSet().getResources())) {
      if (!r.isLoaded()) {
        continue;
      }
      for (TreeIterator<EObject> it = r.getAllContents(); it.hasNext() && users.size() < 10;) {
        EObject o = it.next();
        if (removed.contains(o)) {
          it.prune();
          continue;
        }
        for (EReference ref : o.eClass().getEAllReferences()) {
          // opposites change both ends: a later change there touched the element, which the backend checks
          if (ref.isContainment() || ref.isContainer() || ref.isDerived() || ref.isTransient()
              || ref.getEOpposite() != null) {
            continue;
          }
          Object v = o.eGet(ref, false);
          for (Object x : v instanceof Collection ? (Collection<Object>) v : Collections.singletonList(v)) {
            if (x instanceof EObject && removed.contains(x) && !isUnlinked(unlinked, o, ref, x)) {
              String u = userText(o, (EObject) x);
              if (!users.contains(u)) {
                users.add(u);
              }
            }
          }
        }
      }
    }
    return users;
  }

  private static boolean isUnlinked(Map<EObject, List<Object[]>> unlinked, EObject holder, EReference ref, Object x) {
    for (Object[] fv : unlinked.getOrDefault(holder, List.of())) {
      if (fv[0] == ref && fv[1] == x) {
        return true;
      }
    }
    return false;
  }

  private static String userText(EObject holder, EObject used) {
    String what = DiagramOps.semanticName(used);
    for (EObject p = holder; p != null; p = p.eContainer()) {
      if (p instanceof DRepresentationDescriptor) {
        return "“" + what + "” is in diagram “" + ((DRepresentationDescriptor) p).getName() + "”";
      }
      if (p instanceof org.eclipse.sirius.viewpoint.DRepresentation) {
        return "“" + what + "” is in diagram “" + ((org.eclipse.sirius.viewpoint.DRepresentation) p).getName() + "”";
      }
    }
    if (holder instanceof DSemanticDecorator) {
      return "“" + what + "” is shown in a diagram";
    }
    String id = EcoreUtil.getID(holder);
    return "“" + what + "” is used by " + holder.eClass().getName() + " “" + DiagramOps.semanticName(holder) + "”"
        + (id != null ? " [" + id + "]" : "");
  }
}
