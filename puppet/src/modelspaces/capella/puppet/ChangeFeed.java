// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.emf.common.notify.Notification;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.ResourceSetChangeEvent;
import org.eclipse.emf.transaction.ResourceSetListener;
import org.eclipse.emf.transaction.ResourceSetListenerImpl;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.sirius.business.api.query.DRepresentationQuery;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.viewpoint.DRepresentation;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;

/**
 * M1 of multiplayer: every committed EMF transaction of an open session becomes one journal entry with a global
 * sequence number, the request that caused it (route, user, client), the semantic objects and features it touched, the
 * tree levels to refresh, and the representations whose picture changed. Served as a long-poll ({@link #since}), so a
 * backend can fan it out to all browsers. Transactions caused by read-only requests (lazy refresh during a render) are
 * not published: they are consequences of an earlier change that was.
 */
final class ChangeFeed {

  private static final int MAX = 2000;
  private static final Set<String> READ_ONLY = Set.of("/palette", "/search", "/scenario", "/home", "/filters", "/table", "/toolTargets", "/dropTargets", "/reconnectTargets", "/diagramKinds", "/svg", "/svgmap", "/notation", "/elements", "/tree", "/object",
      "/browse", "/tools", "/diagrams", "/icon", "/file", "/stack", "/models", "/stats", "/openEditor",
      "/treeFilters", "/health", "/save", "/changes", "/probe");

  private static final Deque<Map<String, Object>> log = new ArrayDeque<>();
  private static long seq = 0;
  private static final Object LOCK = new Object();
  private static final Map<Session, ResourceSetListener> listeners = new HashMap<>();

  /**
   * One request = one entry: transactions of the request running on the UI thread are accumulated here and published
   * by {@link #flush()} when the request's UI work ends (an ELK apply is 4 transactions, a tool plus its refresh 2).
   * UI thread only.
   */
  /** Per object: seq of the entry that last touched it (= its version), and who/what that was. */
  private static final Map<String, Long> versions = new java.util.concurrent.ConcurrentHashMap<>();
  private static final Map<String, Entry> lastBy = new java.util.concurrent.ConcurrentHashMap<>();

  static final class Entry {
    final String user;
    final String route;

    Entry(String user, String route) {
      this.user = user;
      this.route = route;
    }
  }

  /** Undo bookkeeping per published operation (in memory, last {@link #MAX_OPS}). */
  static final class Op {
    final long seq;
    final String user;
    final String route;
    final Set<String> objects;
    final Set<String> diagrams;
    /** exact inverse for attribute / single-reference sets: {EObject, feature, old value}, first old value wins */
    final List<Object[]> inverses;
    final boolean structural;
    volatile boolean undone;
    /** for an undo: the seq of the operation it undid */
    Long undoes;
    /** for an undo: done by popping the command stack (not by applying an inverse on top) */
    boolean viaStack;

    Op(long seq, String user, String route, Set<String> objects, Set<String> diagrams, List<Object[]> inverses,
        boolean structural) {
      this.seq = seq;
      this.user = user;
      this.route = route;
      this.objects = new LinkedHashSet<>(objects);
      this.diagrams = new LinkedHashSet<>(diagrams == null ? Set.of() : diagrams);
      // several sets of the same feature: the inverse restores the value before the first one
      List<Object[]> inv = new ArrayList<>();
      for (Object[] i : inverses == null ? List.<Object[]>of() : inverses) {
        if (inv.stream().noneMatch(x -> x[0] == i[0] && x[1] == i[1])) {
          inv.add(i);
        }
      }
      this.inverses = inv;
      this.structural = structural;
    }

    /** automatic follow-up of the user's previous operation (edge routing): undone with it, never on its own */
    boolean isAuxiliary() {
      return "/autoRoute".equals(route);
    }

    boolean isUndo() {
      return route != null && route.startsWith("/undo");
    }
  }

  private static final int MAX_OPS = 1000;
  private static final Map<Long, Op> ops = new LinkedHashMap<>();
  private static List<Object[]> pendingInverses = new ArrayList<>();
  private static boolean pendingStructural;

  /** UI thread. The user's latest operation that is not an undo and not undone. */
  static Op lastOpOf(String user) {
    Op found = null;
    for (Op o : ops.values()) {
      if (!o.isUndo() && !o.isAuxiliary() && !o.undone && java.util.Objects.equals(o.user, user)) {
        found = o;
      }
    }
    return found;
  }

  /** UI thread. Operations after {@code op} touching any of its elements or diagrams (excluding undos of op itself). */
  static List<Op> laterOverlapping(Op op) {
    List<Op> out = new ArrayList<>();
    for (Op o : ops.values()) {
      // an undone operation and its undo cancel out: neither blocks undoing an earlier one
      boolean cancelled = o.undone || o.undoes != null && ops.containsKey(o.undoes) && ops.get(o.undoes).undone
          && o.undoes > op.seq;
      if (!cancelled && o.seq > op.seq && (o.objects.stream().anyMatch(op.objects::contains)
          || o.diagrams.stream().anyMatch(op.diagrams::contains))) {
        out.add(o);
      }
    }
    return out;
  }

  /**
   * UI thread. Is {@code op}'s command on top of the stack? True if it is the last operation, or if everything after
   * it was taken back by stack undos (the undone operations and those undos then left the stack together).
   */
  static boolean isLatest(Op op) {
    for (Op o : ops.values()) {
      if (o.seq <= op.seq) {
        continue;
      }
      boolean popped = o.viaStack || o.isAuxiliary() || o.undone && ops.values().stream().anyMatch(u -> u.viaStack && u.undoes != null && u.undoes == o.seq);
      if (!popped) {
        return false;
      }
    }
    return true;
  }

  static void annotate(String key, Object value) {
    if (pending != null) {
      pending.put(key, value);
    }
  }

  /** Mark the element the user acted on (the rest are side effects, e.g. Capella renaming a Part). UI thread. */
  static void annotateTarget(String id) {
    if (pending != null) {
      pending.put("target", id);
    }
  }

  /** UI thread. Has the current request changed anything yet (any recorded, not yet flushed transaction)? */
  static boolean hasPending() {
    return pending != null;
  }

  /** The latest published seq (what a save made right now contains). */
  static long currentSeq() {
    synchronized (LOCK) {
      return seq;
    }
  }

  static long version(String id) {
    return versions.getOrDefault(id, 0L);
  }

  static Entry lastChange(String id) {
    return lastBy.get(id);
  }

  private static Map<String, Object> pending;
  private static String[] pendingTag;

  private ChangeFeed() {
  }

  static void attach(Session s, String aird) {
    if (listeners.containsKey(s)) {
      return;
    }
    ResourceSetListener l = new ResourceSetListenerImpl() {
      @Override
      public boolean isPostcommitOnly() {
        return true;
      }

      @Override
      public void resourceSetChanged(ResourceSetChangeEvent event) {
        try {
          record(s, aird, event.getNotifications());
        } catch (RuntimeException e) {
          PuppetApplication.log("change feed: " + e);
        }
      }
    };
    s.getTransactionalEditingDomain().addResourceSetListener(l);
    listeners.put(s, l);
  }

  static void detach(Session s) {
    ResourceSetListener l = listeners.remove(s);
    if (l != null && s.getTransactionalEditingDomain() != null) {
      s.getTransactionalEditingDomain().removeResourceSetListener(l);
    }
  }

  private static void record(Session s, String aird, List<Notification> notifications) {
    String[] tag = Ui.currentTag;
    String route = tag == null ? null : tag[0];
    if (route != null && READ_ONLY.contains(route)) {
      return;
    }
    Map<String, Set<String>> objects = new LinkedHashMap<>();
    Set<String> treeParents = new LinkedHashSet<>();
    Set<String> diagrams = new LinkedHashSet<>();
    Map<EObject, String> repCache = new HashMap<>();
    List<Map<String, Object>> details = new ArrayList<>();
    List<Object[]> inverses = new ArrayList<>(); // {EObject, EStructuralFeature, old value}
    boolean[] structural = { false };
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
        objects.computeIfAbsent(id, k -> new LinkedHashSet<>()).add(f);
        describe(n, o, id, f, details);
        Object feat = n.getFeature();
        boolean singleSet = n.getEventType() == Notification.SET && feat instanceof EStructuralFeature
            && !((EStructuralFeature) feat).isMany()
            && !(feat instanceof EReference && (((EReference) feat).isContainment() || ((EReference) feat).isContainer()));
        if (singleSet) {
          inverses.add(new Object[] { o, feat, n.getOldValue() });
        } else {
          structural[0] = true;
        }
        if (o.eContainer() != null && EcoreUtil.getID(o.eContainer()) != null) {
          treeParents.add(EcoreUtil.getID(o.eContainer())); // its row (label, count) lives in the parent's level
        } else if (o.eContainer() == null) {
          treeParents.add(""); // a root
        }
        if (n.getFeature() instanceof EReference && ((EReference) n.getFeature()).isContainment()) {
          treeParents.add(id); // its children changed
        }
      } else {
        String rep = representationOf(o, repCache);
        if (rep != null) {
          diagrams.add(rep);
          structural[0] = true; // notation changes (layouts, created views) are only undoable from the stack top
        }
      }
    }
    if (objects.isEmpty() && diagrams.isEmpty()) {
      return;
    }
    if (tag != null && pending != null && pendingTag == tag) {
      merge(objects, treeParents, diagrams, details);
      pendingInverses.addAll(inverses);
      pendingStructural |= structural[0];
      return;
    }
    flush();
    pending = new LinkedHashMap<>();
    pendingTag = tag;
    pending.put("aird", aird);
    pending.put("route", route);
    pending.put("user", tag == null ? null : tag[1]);
    pending.put("client", tag == null ? null : tag[2]);
    pending.put("objects", new LinkedHashMap<String, Set<String>>());
    pending.put("treeParents", new LinkedHashSet<String>());
    pending.put("diagrams", new LinkedHashSet<String>());
    pending.put("details", new ArrayList<Map<String, Object>>());
    merge(objects, treeParents, diagrams, details);
    pendingInverses = new ArrayList<>(inverses);
    pendingStructural = structural[0];
    if (tag == null) {
      flush(); // not part of a request (e.g. a background job): publish right away
    }
  }

  @SuppressWarnings("unchecked")
  private static void merge(Map<String, Set<String>> objects, Set<String> treeParents, Set<String> diagrams,
      List<Map<String, Object>> details) {
    Map<String, Set<String>> po = (Map<String, Set<String>>) pending.get("objects");
    objects.forEach((k, v) -> po.computeIfAbsent(k, x -> new LinkedHashSet<>()).addAll(v));
    ((Set<String>) pending.get("treeParents")).addAll(treeParents);
    ((Set<String>) pending.get("diagrams")).addAll(diagrams);
    List<Map<String, Object>> pd = (List<Map<String, Object>>) pending.get("details");
    for (Map<String, Object> d : details) {
      // several sets of the same feature in one request: keep the first old and the last new value
      Map<String, Object> same = "set".equals(d.get("op")) ? pd.stream()
          .filter(x -> "set".equals(x.get("op")) && x.get("id").equals(d.get("id")) && x.get("feature").equals(d.get("feature")))
          .findFirst().orElse(null) : null;
      if (same != null) {
        same.put("new", d.get("new"));
      } else if (pd.size() < MAX_DETAILS) {
        pd.add(d);
      }
    }
  }

  private static final int MAX_DETAILS = 100;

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
    if (v == null) {
      return null;
    }
    String t = v instanceof EObject ? DiagramOps.semanticName((EObject) v) : String.valueOf(v);
    if (t != null && t.indexOf('<') >= 0) {
      t = t.replaceAll("<[^>]*>", " ").replaceAll("&nbsp;", " ").replaceAll("\\s+", " ").trim(); // rich text
    }
    return t != null && t.length() > 140 ? t.substring(0, 140) + "…" : t;
  }

  /** Publish the accumulated entry of the request that just finished. UI thread. */
  @SuppressWarnings("unchecked")
  static void flush() {
    if (pending == null) {
      return;
    }
    Map<String, Object> p = pending;
    pending = null;
    pendingTag = null;
    Map<String, Object> objs = new LinkedHashMap<>();
    ((Map<String, Set<String>>) p.get("objects")).forEach((k, v) -> objs.put(k, new ArrayList<>(v)));
    synchronized (LOCK) {
      Map<String, Object> e = Json.obj("seq", ++seq, "time", System.currentTimeMillis(), "aird", p.get("aird"),
          "route", p.get("route"), "user", p.get("user"), "client", p.get("client"), "objects", objs, "treeParents",
          new ArrayList<>((Set<String>) p.get("treeParents")), "diagrams", new ArrayList<>((Set<String>) p.get("diagrams")), "details", p.get("details"), "target", p.get("target"), "undoes", p.get("undoes"), "branch", p.get("branch"), "summary", p.get("summary"));
      log.addLast(e);
      Op op = new Op(seq, (String) p.get("user"), (String) p.get("route"), objs.keySet(),
          (Set<String>) p.get("diagrams"), pendingInverses, pendingStructural);
      ops.put(seq, op);
      while (ops.size() > MAX_OPS) {
        ops.remove(ops.keySet().iterator().next());
      }
      if (p.get("undoes") instanceof Long && ops.containsKey(p.get("undoes"))) {
        ops.get(p.get("undoes")).undone = true;
        op.undoes = (Long) p.get("undoes");
        op.viaStack = "stack".equals(p.get("how"));
      }
      Entry who = new Entry((String) p.get("user"), (String) p.get("route"));
      for (String id : objs.keySet()) {
        versions.put(id, seq);
        lastBy.put(id, who);
      }
      while (log.size() > MAX) {
        log.removeFirst();
      }
      LOCK.notifyAll();
    }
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

  /** Long-poll: entries after {@code since}; waits up to {@code timeoutMs} for the first one. HTTP thread, not UI. */
  static Object since(long since, long timeoutMs) throws InterruptedException {
    long deadline = System.currentTimeMillis() + timeoutMs;
    synchronized (LOCK) {
      // wait only while the client is exactly up to date; a client ahead of us means we restarted: answer now
      while (seq == since && System.currentTimeMillis() < deadline) {
        LOCK.wait(Math.max(1, deadline - System.currentTimeMillis()));
      }
      List<Object> out = new ArrayList<>();
      long oldest = log.isEmpty() ? seq + 1 : (long) log.peekFirst().get("seq");
      for (Map<String, Object> e : log) {
        if ((long) e.get("seq") > since) {
          out.add(e);
        }
      }
      return Json.obj("seq", seq, "reset", since > seq || since >= 0 && since < oldest - 1, "entries", out);
    }
  }
}
