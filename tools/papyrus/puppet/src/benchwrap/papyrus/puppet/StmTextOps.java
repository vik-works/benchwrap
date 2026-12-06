// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

import org.eclipse.emf.common.util.TreeIterator;
import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EAnnotation;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.resource.ResourceSet;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.uml2.uml.Behavior;
import org.eclipse.uml2.uml.BehavioredClassifier;
import org.eclipse.uml2.uml.CallEvent;
import org.eclipse.uml2.uml.ChangeEvent;
import org.eclipse.uml2.uml.Comment;
import org.eclipse.uml2.uml.Constraint;
import org.eclipse.uml2.uml.Element;
import org.eclipse.uml2.uml.Event;
import org.eclipse.uml2.uml.LiteralString;
import org.eclipse.uml2.uml.NamedElement;
import org.eclipse.uml2.uml.OpaqueBehavior;
import org.eclipse.uml2.uml.OpaqueExpression;
import org.eclipse.uml2.uml.Operation;
import org.eclipse.uml2.uml.Package;
import org.eclipse.uml2.uml.PackageableElement;
import org.eclipse.uml2.uml.Property;
import org.eclipse.uml2.uml.Region;
import org.eclipse.uml2.uml.Signal;
import org.eclipse.uml2.uml.SignalEvent;
import org.eclipse.uml2.uml.State;
import org.eclipse.uml2.uml.StateMachine;
import org.eclipse.uml2.uml.TimeEvent;
import org.eclipse.uml2.uml.Transition;
import org.eclipse.uml2.uml.TransitionKind;
import org.eclipse.uml2.uml.Trigger;
import org.eclipse.uml2.uml.TypedElement;
import org.eclipse.uml2.uml.UMLPackage;
import org.eclipse.uml2.uml.ValueSpecification;
import org.eclipse.uml2.uml.Vertex;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Json;

/**
 * /stmTexts: the texts of a state machine Transition (trigger, guard, effect) or State (entry, do, exit, its internal
 * transitions) with their live references, for the app's expression editor, and the names usable in them.
 *
 * <p>The UML is written the way the EULYNX models (generated from the published specifications) hold it: a change
 * trigger is a {@link ChangeEvent} in the transition's nearest package whose change expression is an
 * {@link OpaqueExpression} with body 0 = the expression (language {@code EULYNX}) and body 1 = the display text
 * {@code when( <expr> )} (language {@code Natural Language}), named {@code when(<expr>)}; an event with the same
 * expression is reused, the old one deleted when nothing references it any more (as DB InfraGO's
 * TransitionContentEditor does); a signal trigger is a {@link SignalEvent} of the signal; the guard a
 * {@link Constraint} owned by the transition (ownedRule) with an OpaqueExpression specification; effect, entry, do
 * and exit {@link OpaqueBehavior}s. Every text host gets DB InfraGO's {@link TextReferences} annotation in their
 * plugin's format (detail {@code text}: a copy of the text, {@code refs}: lines {@code start:length:uri} sorted by
 * start, the URI as {@link EcoreUtil#getURI} gives it; no references: no annotation). A reference whose text is not
 * its element's name (any more) is dropped, as the plugin drops stale ones.
 */
final class StmTextOps {

  static final String LANG = "EULYNX";
  static final String NATURAL = "Natural Language";
  private static final int MAX_CANDIDATES = 3000;
  private static final List<String> STATE_PARTS = List.of("entry", "do", "exit");
  private static final List<String> TRANSITION_PARTS = List.of("trigger", "guard", "effect");

  private StmTextOps() {
  }

  // ---------------------------------------------------------------- GET

  static Object get(String di, String id) {
    ModelService.Session s = ModelService.session(di);
    EObject o = ModelService.find(s, id);
    Map<String, Object> out = describe(s, o);
    out.put("candidates", candidates(s, o));
    return out;
  }

  private static Map<String, Object> describe(ModelService.Session s, EObject o) {
    if (o instanceof Transition) {
      Transition t = (Transition) o;
      Map<String, Object> m = transition(s, t);
      m.put("kind", "transition");
      m.put("readOnly", ResourceOps.readOnly(s, t));
      return m;
    }
    if (o instanceof State) {
      State st = (State) o;
      Map<String, Object> m = Json.obj("kind", "state", "id", ModelService.id(st), "name", st.getName(), "readOnly",
          ResourceOps.readOnly(s, st));
      m.put("entry", behaviour(s, st.getEntry()));
      m.put("do", behaviour(s, st.getDoActivity()));
      m.put("exit", behaviour(s, st.getExit()));
      List<Object> internal = new ArrayList<>();
      for (Transition t : internalTransitions(st)) {
        internal.add(transition(s, t));
      }
      m.put("internal", internal);
      return m;
    }
    throw new IllegalArgumentException("not a Transition or State: " + ModelService.id(o) + " (" + o.eClass().getName()
        + ")");
  }

  private static Map<String, Object> transition(ModelService.Session s, Transition t) {
    Map<String, Object> m = Json.obj("id", ModelService.id(t), "source", vertex(s, t.getSource()), "target",
        vertex(s, t.getTarget()), "internal", t.getKind() == TransitionKind.INTERNAL_LITERAL);
    m.put("trigger", trigger(s, t));
    Constraint g = t.getGuard();
    m.put("guard", text(s, g == null ? null : g.getSpecification(), valueText(g == null ? null : g.getSpecification())));
    m.put("effect", behaviour(s, t.getEffect()));
    return m;
  }

  private static Object vertex(ModelService.Session s, Vertex v) {
    return v == null ? null : ModelService.ref(s, v);
  }

  private static Map<String, Object> trigger(ModelService.Session s, Transition t) {
    if (t.getTriggers().isEmpty() || t.getTriggers().get(0).getEvent() == null) {
      return Json.obj("kind", "none", "text", "", "refs", List.of(), "more", Math.max(0, t.getTriggers().size() - 1));
    }
    Event e = t.getTriggers().get(0).getEvent();
    Map<String, Object> m;
    if (e instanceof ChangeEvent) {
      ValueSpecification x = ((ChangeEvent) e).getChangeExpression();
      m = text(s, x, valueText(x));
      m.put("kind", "change");
    } else if (e instanceof SignalEvent && ((SignalEvent) e).getSignal() != null) {
      Signal sig = ((SignalEvent) e).getSignal();
      String name = sig.getName() == null ? "" : sig.getName();
      m = Json.obj("text", name, "refs", name.isEmpty() ? List.of() : List.of(ref(s, 0, name.length(), sig)), "host",
          null);
      m.put("kind", "signal");
    } else if (e instanceof TimeEvent) {
      ValueSpecification x = ((TimeEvent) e).getWhen() == null ? null : ((TimeEvent) e).getWhen().getExpr();
      m = text(s, x, valueText(x));
      m.put("kind", "time"); // shown; not editable here
    } else if (e instanceof CallEvent && ((CallEvent) e).getOperation() != null) {
      Operation op = ((CallEvent) e).getOperation();
      String name = op.getName() == null ? "" : op.getName();
      m = Json.obj("text", name, "refs", name.isEmpty() ? List.of() : List.of(ref(s, 0, name.length(), op)), "host",
          null);
      m.put("kind", "call");
    } else {
      m = Json.obj("text", ModelService.name(e) == null ? "" : ModelService.name(e), "refs", List.of(), "host", null);
      m.put("kind", "other");
    }
    m.put("event", ModelService.id(e));
    m.put("more", t.getTriggers().size() - 1);
    return m;
  }

  private static Map<String, Object> behaviour(ModelService.Session s, Behavior b) {
    return text(s, b, behaviourText(b));
  }

  /** {text, refs:[{start,length,id,name,type}], host}: the references only while the annotation's text is the text. */
  private static Map<String, Object> text(ModelService.Session s, Element host, String text) {
    List<Object> refs = new ArrayList<>();
    ResourceSet rs = s.modelSet;
    for (TextReferences.Ref r : TextReferences.load(host, text)) {
      EObject target = resolve(rs, r.uri);
      Map<String, Object> m = ref(s, r.start, r.length, target);
      if (target == null) {
        m.put("uri", r.uri);
      }
      refs.add(m);
    }
    return Json.obj("text", text, "refs", refs, "host", host == null ? null : ModelService.id(host));
  }

  private static Map<String, Object> ref(ModelService.Session s, int start, int length, EObject target) {
    return Json.obj("start", start, "length", length, "id", target == null ? null : ModelService.id(target), "name",
        target == null ? null : ModelService.name(target), "type", target == null ? null : target.eClass().getName());
  }

  static EObject resolve(ResourceSet rs, String uri) {
    try {
      EObject o = rs.getEObject(URI.createURI(uri), false);
      return o == null || o.eIsProxy() ? null : o;
    } catch (RuntimeException e) {
      return null;
    }
  }

  static String valueText(ValueSpecification v) {
    if (v == null) {
      return "";
    }
    if (v instanceof OpaqueExpression) {
      List<String> b = ((OpaqueExpression) v).getBodies();
      return b.isEmpty() || b.get(0) == null ? "" : b.get(0);
    }
    if (v instanceof LiteralString) {
      return ((LiteralString) v).getValue() == null ? "" : ((LiteralString) v).getValue();
    }
    String sv = v.stringValue();
    return sv == null ? "" : sv;
  }

  static String behaviourText(Behavior b) {
    if (b == null) {
      return "";
    }
    if (b instanceof OpaqueBehavior) {
      List<String> bodies = ((OpaqueBehavior) b).getBodies();
      return bodies.isEmpty() || bodies.get(0) == null ? "" : bodies.get(0);
    }
    return b.getName() == null ? "" : b.getName();
  }

  /** The state's internal transitions: kind internal, source the state, in its region or its own regions. */
  static List<Transition> internalTransitions(State st) {
    Set<Transition> out = new LinkedHashSet<>();
    List<Region> regions = new ArrayList<>(st.getRegions());
    if (st.getContainer() != null) {
      regions.add(0, st.getContainer());
    }
    for (Region r : regions) {
      for (Transition t : r.getTransitions()) {
        if (t.getKind() == TransitionKind.INTERNAL_LITERAL && t.getSource() == st) {
          out.add(t);
        }
      }
    }
    return new ArrayList<>(out);
  }

  // ---------------------------------------------------------------- candidates

  /**
   * The names usable in the texts: the features (ports, properties, operations, inherited ones too) of the block
   * whose behaviour the state machine is, the model's signals, and everything named in a package "External" (the
   * EULYNX models' stand-ins for other documents' elements). By name, then metaclass.
   */
  static List<Object> candidates(ModelService.Session s, EObject o) {
    Map<EObject, String> found = new LinkedHashMap<>();
    StateMachine sm = o instanceof Transition ? ((Transition) o).containingStateMachine()
        : o instanceof State ? ((State) o).containingStateMachine() : null;
    BehavioredClassifier block = sm == null ? null : sm.getContext();
    if (block != null) {
      for (Property p : block.getAllAttributes()) {
        found.putIfAbsent(p, "block");
      }
      for (Operation op : block.getAllOperations()) {
        found.putIfAbsent(op, "block");
      }
    }
    EObject root = EcoreUtil.getRootContainer(o);
    List<EObject> roots = new ArrayList<>();
    for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
      if (r.getURI().isPlatformResource() && "uml".equals(r.getURI().fileExtension())) {
        roots.addAll(r.getContents());
      }
    }
    if (!roots.contains(root)) {
      roots.add(0, root);
    }
    for (EObject r : roots) {
      for (TreeIterator<EObject> it = r.eAllContents(); it.hasNext() && found.size() < MAX_CANDIDATES;) {
        EObject e = it.next();
        if (e instanceof EAnnotation || e instanceof Comment) {
          it.prune();
        } else if (e instanceof Signal) {
          found.putIfAbsent(e, "signal");
        } else if (e instanceof Package && "External".equals(((Package) e).getName())) {
          for (TreeIterator<EObject> ex = e.eAllContents(); ex.hasNext() && found.size() < MAX_CANDIDATES;) {
            EObject x = ex.next();
            if (x instanceof EAnnotation || x instanceof Comment) {
              ex.prune();
            } else if (x instanceof NamedElement && ((NamedElement) x).getName() != null
                && !((NamedElement) x).getName().isEmpty() && !(x instanceof org.eclipse.uml2.uml.ValueSpecification)) {
              found.putIfAbsent(x, "external");
            }
          }
          it.prune();
        } else if (e instanceof Behavior || e instanceof Region) {
          it.prune(); // state machines, activities: nothing to name in a text
        }
      }
    }
    List<Map<String, Object>> out = new ArrayList<>();
    found.forEach((e, scope) -> {
      String name = ((NamedElement) e).getName();
      if (name == null || name.isEmpty()) {
        return;
      }
      out.add(Json.obj("id", ModelService.id(e), "name", name, "metaclass", e.eClass().getName(), "type", typeOf(e),
          "scope", scope));
    });
    out.sort(Comparator.comparing((Map<String, Object> m) -> (String) m.get("name"), String.CASE_INSENSITIVE_ORDER)
        .thenComparing(m -> (String) m.get("metaclass")));
    return new ArrayList<>(out);
  }

  private static String typeOf(EObject e) {
    if (e instanceof TypedElement && ((TypedElement) e).getType() != null) {
      return ((TypedElement) e).getType().getName();
    }
    if (e instanceof Operation && ((Operation) e).getType() != null) {
      return ((Operation) e).getType().getName();
    }
    return null;
  }

  // ---------------------------------------------------------------- POST

  /** One edit (sent text and references) of one part. */
  private static final class Edit {
    final String text;
    final List<TextReferences.Ref> refs;
    final String kind; // trigger only: "change" | "signal" | null (inferred)
    final EObject whole; // the one reference covering the whole text, if any

    Edit(String text, List<TextReferences.Ref> refs, String kind, EObject whole) {
      this.text = text;
      this.refs = refs;
      this.kind = kind;
      this.whole = whole;
    }
  }

  @SuppressWarnings("unchecked")
  static Object post(String di, String id, String body) {
    ModelService.Session s = ModelService.session(di);
    EObject o = ModelService.find(s, id);
    if (!(o instanceof Transition) && !(o instanceof State)) {
      throw new IllegalArgumentException("not a Transition or State: " + id + " (" + o.eClass().getName() + ")");
    }
    Map<String, Object> in = (Map<String, Object>) Json.parse(body == null || body.isBlank() ? "{}" : body);
    List<String> allowed = o instanceof Transition ? TRANSITION_PARTS : STATE_PARTS;
    for (String k : in.keySet()) {
      if (!allowed.contains(k)) {
        throw new IllegalArgumentException("unknown part " + k + " for a " + o.eClass().getName() + " (" + allowed + ")");
      }
    }
    ResourceOps.guard(s, o, "edit the texts of");
    Map<String, Edit> edits = new LinkedHashMap<>();
    for (String k : allowed) {
      if (in.get(k) instanceof Map) {
        edits.put(k, edit(s, (Map<String, Object>) in.get(k)));
      } else if (in.containsKey(k) && in.get(k) == null) {
        edits.put(k, new Edit("", List.of(), null, null));
      }
    }
    // only the parts that change (text or references)
    Map<String, Object> before = describe(s, o);
    List<String> changed = new ArrayList<>();
    edits.forEach((k, e) -> {
      if (differs((Map<String, Object>) before.get(k), e)) {
        changed.add(k);
      }
    });
    long t0 = System.nanoTime();
    if (!changed.isEmpty()) {
      String label = "Edit " + String.join(", ", changed) + " of " + (o instanceof Transition ? "transition " + label(
          (Transition) o) : "state " + ((State) o).getName());
      s.stack().execute(new RecordingCommand(s.domain, label) {
        @Override
        protected void doExecute() {
          for (String k : changed) {
            apply(s, o, k, edits.get(k));
          }
        }
      });
      ChangeFeed.annotateTarget(id);
      ChangeFeed.annotate("summary", label);
    }
    Map<String, Object> out = describe(s, o);
    out.put("changed", changed);
    out.put("noop", changed.isEmpty());
    out.put("ms", (System.nanoTime() - t0) / 1_000_000);
    return out;
  }

  private static String label(Transition t) {
    return name(t.getSource()) + " → " + name(t.getTarget());
  }

  private static String name(Vertex v) {
    return v == null ? "?" : v.getName() == null ? v.eClass().getName() : v.getName();
  }

  @SuppressWarnings("unchecked")
  private static boolean differs(Map<String, Object> cur, Edit e) {
    if (cur == null) {
      return true;
    }
    if (!Objects.equals(cur.get("text"), e.text)) {
      return true;
    }
    if (e.kind != null && cur.get("kind") != null && !e.kind.equals(cur.get("kind"))) {
      return true;
    }
    List<Map<String, Object>> refs = (List<Map<String, Object>>) cur.get("refs");
    if ("signal".equals(cur.get("kind"))) {
      return false; // the signal is the text
    }
    if (refs.size() != e.refs.size()) {
      return true;
    }
    for (int i = 0; i < refs.size(); i++) {
      Map<String, Object> r = refs.get(i);
      TextReferences.Ref n = e.refs.get(i);
      if (((Number) r.get("start")).intValue() != n.start || ((Number) r.get("length")).intValue() != n.length
          || r.get("uri") == null && r.get("id") == null || r.get("uri") != null && !r.get("uri").equals(n.uri)) {
        return true;
      }
      if (r.get("id") != null && !n.uri.endsWith("#" + r.get("id"))) {
        return true;
      }
    }
    return false;
  }

  /** The sent text and references, the references checked (the name at their place) and sorted, overlaps dropped. */
  @SuppressWarnings("unchecked")
  private static Edit edit(ModelService.Session s, Map<String, Object> m) {
    String text = m.get("text") == null ? "" : String.valueOf(m.get("text")).replace("\r\n", "\n").strip();
    String raw = m.get("text") == null ? "" : String.valueOf(m.get("text")).replace("\r\n", "\n");
    int shift = raw.indexOf(text.isEmpty() ? raw : text); // leading blanks stripped: references move with the text
    if (text.isEmpty()) {
      shift = 0;
    }
    List<TextReferences.Ref> refs = new ArrayList<>();
    EObject whole = null;
    if (m.get("refs") instanceof List) {
      List<Object[]> rs = new ArrayList<>();
      for (Object x : (List<Object>) m.get("refs")) {
        if (!(x instanceof Map)) {
          continue;
        }
        Map<String, Object> r = (Map<String, Object>) x;
        if (!(r.get("start") instanceof Number) || !(r.get("length") instanceof Number) || r.get("id") == null) {
          continue;
        }
        int start = ((Number) r.get("start")).intValue() - shift;
        int length = ((Number) r.get("length")).intValue();
        EObject target;
        try {
          target = ModelService.find(s, String.valueOf(r.get("id")));
        } catch (IllegalArgumentException e) {
          continue;
        }
        if (start < 0 || length <= 0 || start + length > text.length() || !(target instanceof NamedElement)
            || !text.substring(start, start + length).equals(((NamedElement) target).getName())) {
          continue; // stale: the text there is not (any more) the element's name
        }
        rs.add(new Object[] { start, length, target });
      }
      rs.sort(Comparator.comparingInt(a -> (Integer) a[0]));
      int pos = 0;
      for (Object[] a : rs) {
        int start = (Integer) a[0];
        if (start < pos) {
          continue;
        }
        refs.add(new TextReferences.Ref(start, (Integer) a[1], EcoreUtil.getURI((EObject) a[2]).toString()));
        pos = start + (Integer) a[1];
        if (start == 0 && (Integer) a[1] == text.length()) {
          whole = (EObject) a[2];
        }
      }
    }
    String kind = m.get("kind") == null ? null : String.valueOf(m.get("kind"));
    if (kind != null && !List.of("change", "signal", "none").contains(kind)) {
      throw new IllegalArgumentException("trigger kind must be change, signal or none, not " + kind);
    }
    return new Edit(text, refs, kind, whole);
  }

  private static void apply(ModelService.Session s, EObject o, String part, Edit e) {
    switch (part) {
    case "trigger":
      setTrigger(s, (Transition) o, e);
      break;
    case "guard":
      setGuard((Transition) o, e);
      break;
    case "effect": {
      Transition t = (Transition) o;
      OpaqueBehavior b = opaque(t.getEffect(), e, () -> t.createEffect(null, UMLPackage.Literals.OPAQUE_BEHAVIOR),
          () -> t.setEffect(null));
      if (b != null) {
        TextReferences.store(b, e.text, e.refs);
      }
      break;
    }
    default: {
      State st = (State) o;
      Behavior cur = "entry".equals(part) ? st.getEntry() : "do".equals(part) ? st.getDoActivity() : st.getExit();
      String name = "do".equals(part) ? "doActivity" : part;
      OpaqueBehavior b = opaque(cur, e, () -> "entry".equals(part)
          ? st.createEntry(name, UMLPackage.Literals.OPAQUE_BEHAVIOR)
          : "do".equals(part) ? st.createDoActivity(name, UMLPackage.Literals.OPAQUE_BEHAVIOR)
              : st.createExit(name, UMLPackage.Literals.OPAQUE_BEHAVIOR),
          () -> {
            if ("entry".equals(part)) {
              st.setEntry(null);
            } else if ("do".equals(part)) {
              st.setDoActivity(null);
            } else {
              st.setExit(null);
            }
          });
      if (b != null) {
        TextReferences.store(b, e.text, e.refs);
      }
    }
    }
  }

  /** The behaviour holding the text (made opaque, body 0 = the text), or null when the text is empty (removed). */
  private static OpaqueBehavior opaque(Behavior cur, Edit e, java.util.function.Supplier<Behavior> create,
      Runnable remove) {
    if (e.text.isEmpty()) {
      if (cur != null) {
        remove.run();
      }
      return null;
    }
    OpaqueBehavior b;
    if (cur instanceof OpaqueBehavior) {
      b = (OpaqueBehavior) cur;
    } else {
      String name = cur == null ? null : cur.getName();
      if (cur != null) {
        remove.run();
      }
      b = (OpaqueBehavior) create.get();
      if (name != null) {
        b.setName(name);
      }
    }
    setBody(b.getBodies(), b.getLanguages(), e.text);
    return b;
  }

  /** Body 0 = the text in language EULYNX (other bodies kept). */
  private static void setBody(List<String> bodies, List<String> languages, String text) {
    if (bodies.isEmpty()) {
      bodies.add(text);
    } else {
      bodies.set(0, text);
    }
    if (languages.isEmpty()) {
      languages.add(LANG);
    }
  }

  private static void setGuard(Transition t, Edit e) {
    Constraint g = t.getGuard();
    if (e.text.isEmpty()) {
      if (g != null) {
        t.setGuard(null);
        if (g.getOwner() == t) {
          g.destroy();
        }
      }
      return;
    }
    if (g == null) {
      g = t.createOwnedRule(null);
      t.setGuard(g);
    }
    OpaqueExpression x;
    if (g.getSpecification() instanceof OpaqueExpression) {
      x = (OpaqueExpression) g.getSpecification();
    } else {
      x = (OpaqueExpression) g.createSpecification(null, null, UMLPackage.Literals.OPAQUE_EXPRESSION);
    }
    setBody(x.getBodies(), x.getLanguages(), e.text);
    TextReferences.store(x, e.text, e.refs);
  }

  private static void setTrigger(ModelService.Session s, Transition t, Edit e) {
    List<Event> old = new ArrayList<>();
    for (Trigger tr : t.getTriggers()) {
      if (tr.getEvent() != null) {
        old.add(tr.getEvent());
      }
    }
    Event ev = null;
    if (!e.text.isEmpty() && !"none".equals(e.kind)) {
      Package pkg = t.getNearestPackage();
      Signal sig = null;
      if ("signal".equals(e.kind) || e.kind == null && e.whole instanceof Signal) {
        sig = e.whole instanceof Signal ? (Signal) e.whole : signalNamed(s, t, e.text);
        if (sig == null) {
          throw new IllegalArgumentException("no signal named “" + e.text + "”");
        }
      }
      ev = sig != null ? signalEvent(pkg, sig) : changeEvent(pkg, e);
    }
    if (ev == null) {
      for (Trigger tr : new ArrayList<>(t.getTriggers())) {
        tr.destroy();
      }
    } else {
      Trigger tr = t.getTriggers().isEmpty() ? t.createTrigger(null) : t.getTriggers().get(0);
      tr.setEvent(ev);
      while (t.getTriggers().size() > 1) {
        t.getTriggers().get(1).destroy();
      }
    }
    // the old events live in the package: delete those nothing references any more (as the EULYNX plugin does)
    ResourceSet rs = s.modelSet;
    for (Event o : old) {
      if (o != ev && o.eContainer() != null && EcoreUtil.UsageCrossReferencer.find(o, rs).isEmpty()) {
        o.destroy();
      }
    }
  }

  private static Signal signalNamed(ModelService.Session s, Transition t, String name) {
    for (Object c : candidates(s, t)) {
      @SuppressWarnings("unchecked")
      Map<String, Object> m = (Map<String, Object>) c;
      if ("Signal".equals(m.get("metaclass")) && name.equals(m.get("name"))) {
        return (Signal) ModelService.find(s, (String) m.get("id"));
      }
    }
    return null;
  }

  private static SignalEvent signalEvent(Package pkg, Signal sig) {
    for (PackageableElement p : pkg.getPackagedElements()) {
      if (p instanceof SignalEvent && ((SignalEvent) p).getSignal() == sig) {
        return (SignalEvent) p;
      }
    }
    SignalEvent se = (SignalEvent) pkg.createPackagedElement(sig.getName(), UMLPackage.Literals.SIGNAL_EVENT);
    se.setSignal(sig);
    return se;
  }

  /** The package's ChangeEvent with this expression (its references refreshed), or a new one. */
  private static ChangeEvent changeEvent(Package pkg, Edit e) {
    for (PackageableElement p : pkg.getPackagedElements()) {
      if (p instanceof ChangeEvent && ((ChangeEvent) p).getChangeExpression() instanceof OpaqueExpression
          && e.text.equals(valueText(((ChangeEvent) p).getChangeExpression()))) {
        OpaqueExpression x = (OpaqueExpression) ((ChangeEvent) p).getChangeExpression();
        TextReferences.store(x, e.text, e.refs);
        return (ChangeEvent) p;
      }
    }
    ChangeEvent ce = (ChangeEvent) pkg.createPackagedElement("when(" + e.text + ")", UMLPackage.Literals.CHANGE_EVENT);
    OpaqueExpression x = (OpaqueExpression) ce.createChangeExpression(null, null,
        UMLPackage.Literals.OPAQUE_EXPRESSION);
    x.getLanguages().add(LANG);
    x.getLanguages().add(NATURAL);
    x.getBodies().add(e.text);
    x.getBodies().add("when( " + e.text + " )");
    TextReferences.store(x, e.text, e.refs);
    return ce;
  }
}
