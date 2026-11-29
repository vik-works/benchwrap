// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;
import java.util.function.Function;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.transaction.ResourceSetChangeEvent;
import org.eclipse.emf.transaction.ResourceSetListener;
import org.eclipse.emf.transaction.ResourceSetListenerImpl;
import org.eclipse.emf.transaction.TransactionalEditingDomain;

/**
 * M1 of multiplayer: every committed EMF transaction of an open session becomes one journal entry with a global
 * sequence number, the request that caused it (route, user, client), the semantic objects and features it touched, the
 * tree levels to refresh, and the representations whose picture changed. Served as a long-poll ({@link #since}), so a
 * backend can fan it out to all browsers. Transactions caused by read-only requests (lazy refresh during a render) are
 * not published: they are consequences of an earlier change that was.
 * <p>
 * The tool turns the notifications of a transaction into a {@link Batch} (which objects are semantic, which diagram a
 * notation object belongs to, how features are named) and hands it to {@link #record}; the journal, the per-object
 * versions and the undo bookkeeping are shared.
 */
public final class ChangeFeed {

  private static final int MAX = 2000;
  private static final Deque<Map<String, Object>> log = new ArrayDeque<>();
  private static long seq = 0;
  private static final Object LOCK = new Object();
  private static final Map<Object, ResourceSetListener> listeners = new HashMap<>();

  /**
   * One request = one entry: transactions of the request running on the UI thread are accumulated here and published
   * by {@link #flush()} when the request's UI work ends (an ELK apply is 4 transactions, a tool plus its refresh 2).
   * UI thread only.
   */
  /** Per object: seq of the entry that last touched it (= its version), and who/what that was. */
  private static final Map<String, Long> versions = new java.util.concurrent.ConcurrentHashMap<>();
  private static final Map<String, Entry> lastBy = new java.util.concurrent.ConcurrentHashMap<>();

  public static final class Entry {
    public final String user;
    public final String route;

    Entry(String user, String route) {
      this.user = user;
      this.route = route;
    }
  }

  /** Undo bookkeeping per published operation (in memory, last {@link #MAX_OPS}). */
  public static final class Op {
    public final long seq;
    public final String user;
    public final String route;
    public final Set<String> objects;
    public final Set<String> diagrams;
    /** exact inverse for attribute / single-reference sets: {EObject, feature, old value}, first old value wins */
    public final List<Object[]> inverses;
    public final boolean structural;
    public volatile boolean undone;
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

  /**
   * Whose an operation is, for per-user undo: the user it was done as, with the assistant's marker dropped, so
   * "Ada (assistant)" (a plan the assistant applied for Ada) is Ada's. Both sides percent-encoded or not.
   */
  public static String owner(String user) {
    if (user == null) {
      return null;
    }
    String u;
    try {
      u = java.net.URLDecoder.decode(user, java.nio.charset.StandardCharsets.UTF_8);
    } catch (IllegalArgumentException e) {
      u = user;
    }
    return u.endsWith(" (assistant)") ? u.substring(0, u.length() - " (assistant)".length()) : u;
  }

  /** UI thread. The user's latest operation (their own or their assistant's) that is not an undo and not undone. */
  public static Op lastOpOf(String user) {
    Op found = null;
    String me = owner(user);
    for (Op o : ops.values()) {
      if (!o.isUndo() && !o.isAuxiliary() && !o.undone && java.util.Objects.equals(owner(o.user), me)) {
        found = o;
      }
    }
    return found;
  }

  /** UI thread. Operations after {@code op} touching any of its elements or diagrams (excluding undos of op itself). */
  public static List<Op> laterOverlapping(Op op) {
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
  public static boolean isLatest(Op op) {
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

  public static void annotate(String key, Object value) {
    if (pending != null) {
      pending.put(key, value);
    }
  }

  /** Mark the element the user acted on (the rest are side effects, e.g. the tool renaming a Part). UI thread. */
  public static void annotateTarget(String id) {
    if (pending != null) {
      pending.put("target", id);
    }
  }

  /** UI thread. Has the current request changed anything yet (any recorded, not yet flushed transaction)? */
  public static boolean hasPending() {
    return pending != null;
  }

  /** The latest published seq (what a save made right now contains). */
  public static long currentSeq() {
    synchronized (LOCK) {
      return seq;
    }
  }

  public static long version(String id) {
    return versions.getOrDefault(id, 0L);
  }

  public static Entry lastChange(String id) {
    return lastBy.get(id);
  }

  private static Map<String, Object> pending;
  private static String[] pendingTag;

  private ChangeFeed() {
  }

  /**
   * Listen to the committed transactions of a model's editing domain; {@code recorder} classifies each event's
   * notifications and calls {@link #record}. Its failures are logged, never thrown into the commit.
   */
  public static void attach(Object key, TransactionalEditingDomain domain, Consumer<ResourceSetChangeEvent> recorder) {
    if (listeners.containsKey(key)) {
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
          recorder.accept(event);
        } catch (RuntimeException e) {
          Log.log("change feed: " + e);
        }
      }
    };
    domain.addResourceSetListener(l);
    listeners.put(key, l);
  }

  public static void detach(Object key, TransactionalEditingDomain domain) {
    ResourceSetListener l = listeners.remove(key);
    if (l != null && domain != null) {
      domain.removeResourceSetListener(l);
    }
  }

  /** What one transaction changed, as the tool classified it. */
  public static final class Batch {
    /** semantic object id -> names of the features that changed */
    public final Map<String, Set<String>> objects = new LinkedHashMap<>();
    /** tree levels to refresh: parent ids, "" for the roots */
    public final Set<String> treeParents = new LinkedHashSet<>();
    /** representations whose picture changed */
    public final Set<String> diagrams = new LinkedHashSet<>();
    /** human-readable facts (see {@link #text}) */
    public final List<Map<String, Object>> details = new ArrayList<>();
    /** {EObject, EStructuralFeature, old value} of single-valued sets */
    public final List<Object[]> inverses = new ArrayList<>();
    /** anything but single-valued sets: only undoable from the stack top */
    public boolean structural;
  }

  /** UI thread. Whether the request running now may publish changes (false for read-only routes). */
  public static boolean recording() {
    String[] tag = Ui.currentTag;
    String route = tag == null ? null : tag[0];
    Tool tool = Server.tool();
    return route == null || tool == null || !tool.readOnlyRoutes().contains(route);
  }

  /** UI thread. Add a transaction's changes to the entry of the request running now. */
  public static void record(String model, Batch b) {
    String[] tag = Ui.currentTag;
    String route = tag == null ? null : tag[0];
    if (!recording()) {
      return;
    }
    Map<String, Set<String>> objects = b.objects;
    Set<String> treeParents = b.treeParents;
    Set<String> diagrams = b.diagrams;
    List<Map<String, Object>> details = b.details;
    List<Object[]> inverses = b.inverses;
    boolean[] structural = { b.structural };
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
    pending.put("model", model);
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

  /** A value as history messages show it: objects by name, rich text as plain text, at most 140 characters. */
  public static String text(Object v, Function<EObject, String> name) {
    if (v == null) {
      return null;
    }
    String t = v instanceof EObject ? name.apply((EObject) v) : String.valueOf(v);
    if (t != null && t.indexOf('<') >= 0) {
      t = t.replaceAll("<[^>]*>", " ").replaceAll("&nbsp;", " ").replaceAll("\\s+", " ").trim(); // rich text
    }
    return t != null && t.length() > 140 ? t.substring(0, 140) + "…" : t;
  }

  /** Publish the accumulated entry of the request that just finished. UI thread. */
  @SuppressWarnings("unchecked")
  public static void flush() {
    if (pending == null) {
      return;
    }
    Map<String, Object> p = pending;
    pending = null;
    pendingTag = null;
    Map<String, Object> objs = new LinkedHashMap<>();
    ((Map<String, Set<String>>) p.get("objects")).forEach((k, v) -> objs.put(k, new ArrayList<>(v)));
    synchronized (LOCK) {
      Map<String, Object> e = Json.obj("seq", ++seq, "time", System.currentTimeMillis());
      Tool tool = Server.tool();
      e.putAll(tool != null ? tool.feedHead((String) p.get("model"), (String) p.get("route"))
          : Json.obj("model", p.get("model"), "route", p.get("route")));
      e.putAll(Json.obj("user", p.get("user"), "client", p.get("client"), "objects", objs, "treeParents",
          new ArrayList<>((Set<String>) p.get("treeParents")), "diagrams", new ArrayList<>((Set<String>) p.get("diagrams")), "details", p.get("details"), "target", p.get("target"), "undoes", p.get("undoes"), "branch", p.get("branch"), "summary", p.get("summary")));
      if (p.get("reverts") != null) { // an undo of historian commits (Undo from history): their hashes
        e.put("reverts", p.get("reverts"));
      }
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

  /** Long-poll: entries after {@code since}; waits up to {@code timeoutMs} for the first one. HTTP thread, not UI. */
  public static Object since(long since, long timeoutMs) throws InterruptedException {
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
