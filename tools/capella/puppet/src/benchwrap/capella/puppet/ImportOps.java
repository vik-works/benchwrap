// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.diffmerge.diffdata.impl.EComparisonImpl;
import org.eclipse.emf.diffmerge.generic.api.IMatch;
import org.eclipse.emf.diffmerge.generic.api.Role;
import org.eclipse.emf.diffmerge.generic.api.diff.IAttributeValuePresence;
import org.eclipse.emf.diffmerge.generic.api.diff.IDifference;
import org.eclipse.emf.diffmerge.generic.api.diff.IElementPresence;
import org.eclipse.emf.diffmerge.generic.api.diff.IElementRelativeDifference;
import org.eclipse.emf.diffmerge.generic.api.diff.IPresenceDifference;
import org.eclipse.emf.diffmerge.generic.api.diff.IReferenceValuePresence;
import org.eclipse.emf.diffmerge.generic.api.diff.IValuePresence;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.resource.impl.ResourceSetImpl;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;
import org.polarsys.capella.core.compare.CapellaDiffPolicy;
import org.polarsys.capella.core.compare.CapellaMatchPolicy;
import org.polarsys.capella.core.compare.CapellaMergePolicy;
import org.polarsys.capella.core.compare.CapellaScope;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/**
 * Multiplayer M5: the supervised import of work done outside the live session (desktop Capella, capellambse scripts,
 * git branches). A 3-way comparison with Capella's own EMF Diff/Merge policies:
 * target = the live model (in the session), reference = the incoming branch's .capella, ancestor = their merge base.
 * Only the changes made on the incoming side are offered; conflicts (both sides changed the same thing) are flagged.
 * Merging runs as ONE operation through the queue, so it is attributed to the person importing and committed by the
 * historian like any other change. Semantic model only: diagrams refresh from it (layouts are not imported).
 */
final class ImportOps {

  private static final class Pending {
    final EComparisonImpl comparison;
    final List<IDifference<EObject>> incoming;
    final String branch;

    Pending(EComparisonImpl c, List<IDifference<EObject>> incoming, String branch) {
      this.comparison = c;
      this.incoming = incoming;
      this.branch = branch;
    }
  }

  private static final Map<String, Pending> pending = new LinkedHashMap<>();

  private ImportOps() {
  }

  static Resource liveSemantic(Session s) {
    for (Resource r : s.getSemanticResources()) {
      if ("capella".equals(r.getURI().fileExtension())) {
        return r;
      }
    }
    throw new IllegalStateException("no .capella resource in the session");
  }

  static Object compare(String aird, String incomingPath, String ancestorPath, String branch) {
    Session s = ModelService.session(aird);
    long t = System.nanoTime();
    EComparisonImpl c = compute(s, incomingPath, ancestorPath);
    List<IDifference<EObject>> incoming = new ArrayList<>();
    List<Object> out = new ArrayList<>();
    int liveOnly = 0;
    for (IDifference<EObject> d : c.getRemainingDifferences()) {
      if (!(d instanceof IPresenceDifference)) {
        continue;
      }
      Role role = ((IPresenceDifference<EObject>) d).getPresenceRole();
      if (!fromIncoming(d)) {
        liveOnly++;
        continue;
      }
      Map<String, Object> desc = describe(d, role);
      if (desc == null) {
        continue; // implied by another difference (containment of an added element, opposites, order)
      }
      desc.put("index", incoming.size());
      desc.put("conflict", d.isConflicting());
      incoming.add(d);
      out.add(desc);
    }
    String token = UUID.randomUUID().toString();
    pending.clear(); // one import at a time
    pending.put(token, new Pending(c, incoming, branch));
    return Json.obj("token", token, "branch", branch, "differences", out, "incoming", incoming.size(), "liveOnly",
        liveOnly, "ms", (System.nanoTime() - t) / 1_000_000);
  }

  /**
   * Changed on the incoming side: present only there and new vs ancestor, or present here and as in the ancestor.
   * Only for a {@link IPresenceDifference}.
   */
  static boolean fromIncoming(IDifference<EObject> d) {
    Role role = ((IPresenceDifference<EObject>) d).getPresenceRole();
    return role == Role.REFERENCE != d.isAlignedWithAncestor();
  }

  /** The 3-way comparison: target = the live model of the session, reference = incoming, ancestor = ancestor. */
  static EComparisonImpl compute(Session s, String incomingPath, String ancestorPath) {
    Resource live = liveSemantic(s);
    CapellaScope target = new CapellaScope(live.getURI(), s.getTransactionalEditingDomain(), false);
    CapellaScope reference = new CapellaScope(URI.createFileURI(incomingPath), new ResourceSetImpl(), true);
    CapellaScope ancestor = new CapellaScope(URI.createFileURI(ancestorPath), new ResourceSetImpl(), true);
    // persistent scopes load lazily: without an explicit load the comparison sees empty models
    for (CapellaScope sc : List.of(target, reference, ancestor)) {
      org.eclipse.core.runtime.IStatus st = sc.load();
      if (!st.isOK()) {
        throw new IllegalStateException("cannot load " + sc + ": " + st.getMessage());
      }
    }
    EComparisonImpl c = new EComparisonImpl(target, reference, ancestor);
    c.compute(new CapellaMatchPolicy(), new CapellaDiffPolicy(), new CapellaMergePolicy(), new NullProgressMonitor());
    return c;
  }

  static Map<String, Object> describe(IDifference<EObject> d, Role role) {
    if (d instanceof IElementPresence) {
      IElementPresence<EObject> p = (IElementPresence<EObject>) d;
      EObject e = p.getElement();
      IMatch<EObject> owner = p.getOwnerMatch();
      EObject parent = owner == null ? null : owner.get(role);
      return Json.obj("op", role == Role.REFERENCE ? "add" : "remove", "id", EcoreUtil.getID(e), "name",
          DiagramOps.semanticName(e), "type", e.eClass().getName(), "parent",
          parent == null ? null : DiagramOps.semanticName(parent));
    }
    if (!(d instanceof IValuePresence) || !(d instanceof IElementRelativeDifference)) {
      return null;
    }
    IValuePresence<EObject> vp = (IValuePresence<EObject>) d;
    if (vp.isOrder()) {
      return null;
    }
    EObject e = ((IElementRelativeDifference<EObject>) d).getElementMatch().get(Role.TARGET);
    if (e == null) {
      return null; // value on an element that is itself added: covered by the element presence
    }
    String feature = vp.getFeature() instanceof EStructuralFeature ? ((EStructuralFeature) vp.getFeature()).getName()
        : String.valueOf(vp.getFeature());
    if (d instanceof IReferenceValuePresence && ((IReferenceValuePresence<EObject>) d).isContainment()) {
      return null;
    }
    Object value = d instanceof IAttributeValuePresence ? vp.getValue() : ((IReferenceValuePresence<EObject>) d).getValue();
    String v = value instanceof EObject ? DiagramOps.semanticName((EObject) value) : String.valueOf(value);
    if (v != null && v.indexOf('<') >= 0) {
      v = v.replaceAll("<[^>]*>", " ").replaceAll("&nbsp;", " ").replaceAll("\\s+", " ").trim();
    }
    if (v != null && v.length() > 140) {
      v = v.substring(0, 140) + "…";
    }
    boolean many = vp.isManyFeature();
    String op = !many ? (role == Role.REFERENCE ? "set" : "unset") : role == Role.REFERENCE ? "addValue" : "removeValue";
    if (!many && role == Role.TARGET) {
      return null; // the old value of a single-valued change: the REFERENCE side carries the new one
    }
    return Json.obj("op", op, "id", EcoreUtil.getID(e), "name", DiagramOps.semanticName(e), "type",
        e.eClass().getName(), "feature", feature, "value", v);
  }

  /** Merge the chosen incoming differences (all non-conflicting if {@code indices} is null) into the live model. */
  static Object merge(String aird, String token, Collection<Integer> indices) {
    Session s = ModelService.session(aird);
    Pending p = pending.get(token);
    if (p == null) {
      throw new IllegalArgumentException("unknown or expired import " + token + ": preview again");
    }
    List<IDifference<EObject>> chosen = new ArrayList<>();
    for (int i = 0; i < p.incoming.size(); i++) {
      IDifference<EObject> d = p.incoming.get(i);
      if (indices == null ? !d.isConflicting() : indices.contains(i)) {
        chosen.add(d);
      }
    }
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    int[] merged = { 0 };
    long t = System.nanoTime();
    domain.getCommandStack().execute(new RecordingCommand(domain, "import " + p.branch) {
      @Override
      protected void doExecute() {
        merged[0] = p.comparison.merge(chosen, Role.TARGET, true, new NullProgressMonitor()).size();
      }
    });
    DiagramOps.changes++;
    ChangeFeed.annotate("branch", p.branch);
    ChangeFeed.flush();
    pending.remove(token);
    return Json.obj("merged", merged[0], "chosen", chosen.size(), "branch", p.branch, "ms",
        (System.nanoTime() - t) / 1_000_000, "seq", ChangeFeed.currentSeq(), "interactions", Ui.drainEvents());
  }
}
