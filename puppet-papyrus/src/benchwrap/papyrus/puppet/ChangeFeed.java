// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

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
import org.eclipse.emf.transaction.ResourceSetChangeEvent;
import org.eclipse.emf.transaction.ResourceSetListener;
import org.eclipse.emf.transaction.ResourceSetListenerImpl;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.uml2.uml.Element;
import org.eclipse.uml2.uml.util.UMLUtil;

/**
 * The change feed, same format as the Capella puppet's (docs/puppet-api.md §2.5): every committed EMF transaction of
 * an open model becomes part of one journal entry per request, with a global sequence number, the request that caused
 * it (route, stable {@code op}, user, client), the semantic objects and features it touched, the tree levels to
 * refresh and the diagrams whose picture changed. Served as a long poll ({@link #since}). Transactions caused by
 * read-only requests are not published.
 * <p>
 * Papyrus specifics: "semantic" = objects of the {@code .uml} resources (and anything else that is not notation or
 * the sash model); stereotype applications (SysML's Block, Requirement, ...) are reported as their base element, so a
 * change to a Requirement's text is a change of that Requirement. Notation objects map to the diagram that contains
 * them (diagram uid = the GMF Diagram's xmi:id).
 */
final class ChangeFeed {

  private static final int MAX = 2000;
  static final Set<String> READ_ONLY = Set.of("/palette", "/search", "/svg", "/svgmap", "/notation", "/tree", "/object",
      "/diagrams", "/icon", "/models", "/stats", "/health", "/save", "/changes", "/capabilities", "/creatable",
      "/diagramKinds", "/toolTargets", "/dropTargets", "/stack");

  private static final Deque<Map<String, Object>> log = new ArrayDeque<>();
  private static long seq = 0;
  private static final Object LOCK = new Object();
  private static final Map<ModelService.Session, ResourceSetListener> listeners = new HashMap<>();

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

  /** Undo bookkeeping per published operation (in memory, last {@link #MAX_OPS}). Same rules as the Capella puppet. */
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
    Long undoes;
    boolean viaStack;

    Op(long seq, String user, String route, Set<String> objects, Set<String> diagrams, List<Object[]> inverses,
        boolean structural) {
      this.seq = seq;
      this.user = user;
      this.route = route;
      this.objects = new LinkedHashSet<>(objects);
      this.diagrams = new LinkedHashSet<>(diagrams == null ? Set.of() : diagrams);
      List<Object[]> inv = new ArrayList<>();
      for (Object[] i : inverses == null ? List.<Object[]>of() : inverses) {
        if (inv.stream().noneMatch(x -> x[0] == i[0] && x[1] == i[1])) {
          inv.add(i);
        }
      }
      this.inverses = inv;
      this.structural = structural;
    }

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
  private static Map<String, Object> pending;
  private static String[] pendingTag;

  private ChangeFeed() {
  }

  /** The stable operation name for a route (docs/puppet-api.md §4: consumers should branch on this, not on paths). */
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

  static Op lastOpOf(String user) {
    Op found = null;
    for (Op o : ops.values()) {
      if (!o.isUndo() && !o.isAuxiliary() && !o.undone && java.util.Objects.equals(o.user, user)) {
        found = o;
      }
    }
    return found;
  }

  static List<Op> laterOverlapping(Op op) {
    List<Op> out = new ArrayList<>();
    for (Op o : ops.values()) {
      boolean cancelled = o.undone || o.undoes != null && ops.containsKey(o.undoes) && ops.get(o.undoes).undone
          && o.undoes > op.seq;
      if (!cancelled && o.seq > op.seq && (o.objects.stream().anyMatch(op.objects::contains)
          || o.diagrams.stream().anyMatch(op.diagrams::contains))) {
        out.add(o);
      }
    }
    return out;
  }

  static boolean isLatest(Op op) {
    for (Op o : ops.values()) {
      if (o.seq <= op.seq) {
        continue;
      }
      boolean popped = o.viaStack || o.isAuxiliary()
          || o.undone && ops.values().stream().anyMatch(u -> u.viaStack && u.undoes != null && u.undoes == o.seq);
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

  static void annotateTarget(String id) {
    annotate("target", id);
  }

  static boolean hasPending() {
    return pending != null;
  }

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

  static void attach(ModelService.Session s) {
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
        } catch (RuntimeException e) {
          PuppetApplication.log("change feed: " + e);
        }
      }
    };
    s.domain.addResourceSetListener(l);
    listeners.put(s, l);
  }

  static void detach(ModelService.Session s) {
    ResourceSetListener l = listeners.remove(s);
    if (l != null) {
      s.domain.removeResourceSetListener(l);
    }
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
    String[] tag = Ui.currentTag;
    String route = tag == null ? null : tag[0];
    if (route != null && READ_ONLY.contains(route)) {
      return;
    }
    Map<String, Set<String>> objects = new LinkedHashMap<>();
    Set<String> treeParents = new LinkedHashSet<>();
    Set<String> diagrams = new LinkedHashSet<>();
    List<Map<String, Object>> details = new ArrayList<>();
    List<Object[]> inverses = new ArrayList<>();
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
    pending.put("model", s.di);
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
      flush();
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
      Map<String, Object> same = "set".equals(d.get("op")) ? pd.stream()
          .filter(x -> "set".equals(x.get("op")) && x.get("id").equals(d.get("id"))
              && x.get("feature").equals(d.get("feature")))
          .findFirst().orElse(null) : null;
      if (same != null) {
        same.put("new", d.get("new"));
      } else if (pd.size() < MAX_DETAILS) {
        pd.add(d);
      }
    }
  }

  private static final int MAX_DETAILS = 100;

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
    if (v == null) {
      return null;
    }
    String t = v instanceof EObject ? ModelService.name((EObject) v) : String.valueOf(v);
    if (t != null && t.indexOf('<') >= 0) {
      t = t.replaceAll("<[^>]*>", " ").replaceAll("&nbsp;", " ").replaceAll("\\s+", " ").trim();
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
      String route = (String) p.get("route");
      Map<String, Object> e = Json.obj("seq", ++seq, "time", System.currentTimeMillis(), "aird", p.get("model"),
          "model", p.get("model"), "route", route, "op", op(route), "user", p.get("user"), "client",
          p.get("client"), "objects", objs, "treeParents", new ArrayList<>((Set<String>) p.get("treeParents")),
          "diagrams", new ArrayList<>((Set<String>) p.get("diagrams")), "details", p.get("details"), "target",
          p.get("target"), "undoes", p.get("undoes"), "branch", p.get("branch"), "summary", p.get("summary"));
      log.addLast(e);
      Op op = new Op(seq, (String) p.get("user"), route, objs.keySet(), (Set<String>) p.get("diagrams"),
          pendingInverses, pendingStructural);
      ops.put(seq, op);
      while (ops.size() > MAX_OPS) {
        ops.remove(ops.keySet().iterator().next());
      }
      if (p.get("undoes") instanceof Long && ops.containsKey(p.get("undoes"))) {
        ops.get(p.get("undoes")).undone = true;
        op.undoes = (Long) p.get("undoes");
        op.viaStack = "stack".equals(p.get("how"));
      }
      Entry who = new Entry((String) p.get("user"), route);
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

  /** Long poll: entries after {@code since}; waits up to {@code timeoutMs} for the first one. HTTP thread. */
  static Object since(long since, long timeoutMs) throws InterruptedException {
    long deadline = System.currentTimeMillis() + timeoutMs;
    synchronized (LOCK) {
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
