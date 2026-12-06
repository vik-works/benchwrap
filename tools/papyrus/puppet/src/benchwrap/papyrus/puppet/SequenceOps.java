// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0
package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.core.runtime.IAdaptable;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.gmf.runtime.diagram.core.preferences.PreferencesHint;
import org.eclipse.gmf.runtime.diagram.core.services.ViewService;
import org.eclipse.gmf.runtime.diagram.core.util.ViewUtil;
import org.eclipse.gmf.runtime.emf.type.core.IElementType;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.Edge;
import org.eclipse.gmf.runtime.notation.Node;
import org.eclipse.gmf.runtime.notation.NotationFactory;
import org.eclipse.gmf.runtime.notation.StringListValueStyle;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.uml.diagram.sequence.part.UMLVisualIDRegistry;
import org.eclipse.papyrus.uml.diagram.sequence.providers.UMLElementTypes;
import org.eclipse.uml2.uml.Lifeline;
import org.eclipse.uml2.uml.Message;
import org.eclipse.uml2.uml.MessageOccurrenceSpecification;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * Papyrus' GMF sequence diagram ({@code org.eclipse.papyrus.uml.diagram.sequence}) for an Interaction that already
 * holds its lifelines, messages and fragments: shows them, each where the caller says.
 *
 * <p>Why not {@code /drop}: in Papyrus 7.1 the Interaction's compartment ({@code CInteractionInteractionCompartmentEditPart})
 * replaces the sequence diagram's drop policy with a plain GMF one (bug 582412, meant for operands), so a Lifeline,
 * Message or CombinedFragment dragged from the model explorer is refused there, and the diagram background does not
 * take them either. So the views are made the way Papyrus' own view providers make them ({@code ViewService} with the
 * visual id Papyrus' registry gives for that container and element: labels, compartments and styles as a drop or a
 * palette tool would create them), then placed with {@link LayoutOps} (absolute coordinates, as {@code /layout}).
 *
 * <p>Containers: a lifeline, a combined fragment or an interaction use of the Interaction goes into the Interaction's
 * compartment, an operand into its fragment's compartment, a fragment inside an operand into the operand's shape
 * (whatever the registry accepts: the owner's compartments first, then the owner's shape). A message is an edge from
 * the lifeline its send event covers to the lifeline its receive event covers ({@code Message_AsynchEdge},
 * {@code Message_SynchEdge}, … by its sort). Elements are taken in the order given (owners first); one already shown is
 * left as it is.
 */
final class SequenceOps {
  private SequenceOps() {
  }

  /**
   * {@code POST /sequenceViews?uid} body {@code {elements:[id…], classes:{id:[cssClass…]}, nodes:{id | "<id>:<viewType>":{x,y,w,h}},
   * edges:{messageId:{points|bendpoints, routing?}}, labels:{"<id>:<viewType>":{x,y}}}}: creates the views of the
   * elements, each with the given CSS classes (Papyrus' {@code cssClass} style, for the project's style sheet) (one
   * undo step), then
   * applies the boxes, edges and labels like {@code /layout} with the element ids replaced by their new views (a second
   * step). Answers {@code {views:{id: viewUid}, shown:[id] (already there), refused:{id: reason}, layout, ms,
   * interactions}}.
   */
  @SuppressWarnings("unchecked")
  static Object views(String di, String uid, String body) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    Map<String, Object> in = (Map<String, Object>) Json.parse(body == null || body.isBlank() ? "{}" : body);
    List<String> ids = (List<String>) in.getOrDefault("elements", List.of());
    Map<String, Object> classes = (Map<String, Object>) in.getOrDefault("classes", Map.of());
    List<EObject> elements = new ArrayList<>();
    for (String id : ids) {
      elements.add(ModelService.find(s, id));
    }
    long t0 = System.nanoTime();
    Map<String, String> views = new LinkedHashMap<>();
    List<String> shown = new ArrayList<>();
    Map<String, String> refused = new LinkedHashMap<>();
    RenderOps.withEditParts(s, d, (dep, gen) -> {
      PreferencesHint hint = dep.getDiagramPreferencesHint();
      s.stack().execute(new RecordingCommand(s.domain, "Show " + elements.size() + " scenario elements") {
        @Override
        protected void doExecute() {
          for (EObject e : elements) {
            String id = ModelService.id(e);
            if (shape(d, e) != null) {
              shown.add(id);
              continue;
            }
            try {
              View v = e instanceof Message ? edge(d, (Message) e, hint) : node(d, e, hint);
              views.put(id, ModelService.id(v));
              Object cls = classes.get(id);
              if (cls instanceof List && !((List<?>) cls).isEmpty()) { // Papyrus' "CSS class" of a view
                StringListValueStyle st = NotationFactory.eINSTANCE.createStringListValueStyle();
                st.setName("cssClass");
                for (Object c : (List<?>) cls) {
                  st.getStringListValue().add(String.valueOf(c));
                }
                v.getStyles().add(st);
              }
            } catch (RuntimeException ex) {
              refused.put(id, ex.getMessage());
            }
          }
        }
      });
      dep.getViewer().flush();
      return null;
    });
    ChangeFeed.annotate("summary", "Show " + views.size() + " elements on " + d.getName());
    Object layout = null;
    Map<String, Object> nodesIn = (Map<String, Object>) in.getOrDefault("nodes", Map.of());
    Map<String, Object> edgesIn = (Map<String, Object>) in.getOrDefault("edges", Map.of());
    Map<String, Object> labelsIn = (Map<String, Object>) in.getOrDefault("labels", Map.of());
    if (!nodesIn.isEmpty() || !edgesIn.isEmpty() || !labelsIn.isEmpty()) {
      Map<String, Object> nodes = new LinkedHashMap<>();
      Map<String, Object> edges = new LinkedHashMap<>();
      Map<String, Object> labels = new LinkedHashMap<>();
      nodesIn.forEach((key, v) -> nodes.put(childUid(s, d, key), v));
      edgesIn.forEach((id, v) -> edges.put(viewUid(s, d, id), v));
      labelsIn.forEach((key, v) -> {
        int c = key.indexOf(':');
        labels.put(c < 0 ? viewUid(s, d, key) : viewUid(s, d, key.substring(0, c)) + key.substring(c), v);
      });
      layout = LayoutOps.apply(di, uid, Json.write(Json.obj("nodes", nodes, "edges", edges, "labels", labels)), "layout");
    }
    return Json.obj("views", views, "shown", shown, "refused", refused, "layout", layout, "ms",
        (System.nanoTime() - t0) / 1_000_000, "interactions", Ui.drainEvents());
  }

  /** {@code "<id>:<viewType>"}: that child view of the element's shape (an operand's guard, a lifeline's name); else as viewUid. */
  private static String childUid(ModelService.Session s, Diagram d, String key) {
    int c = key.indexOf(':');
    if (c < 0) {
      return viewUid(s, d, key);
    }
    String type = key.substring(c + 1);
    View sh;
    try {
      sh = shape(d, ModelService.find(s, key.substring(0, c)));
    } catch (RuntimeException e) {
      return key;
    }
    if (sh != null) {
      for (var it = sh.eAllContents(); it.hasNext();) {
        Object o = it.next();
        if (o instanceof View && type.equals(((View) o).getType())) {
          return ModelService.id((View) o);
        }
      }
    }
    return key;
  }

  /** The view uid of an element shown on the diagram (its shape or edge), else the id itself (a view uid already). */
  private static String viewUid(ModelService.Session s, Diagram d, String id) {
    EObject o;
    try {
      o = ModelService.find(s, id);
    } catch (RuntimeException e) {
      return id;
    }
    if (o instanceof View) {
      return id;
    }
    View v = shape(d, o);
    return v == null ? id : ModelService.id(v);
  }

  /** The element's primary view: a shape (not one of its labels or compartments) or an edge. */
  static View shape(Diagram d, EObject e) {
    for (Object o : d.getEdges()) {
      if (o instanceof Edge && ((Edge) o).getElement() == e) {
        return (View) o;
      }
    }
    for (var it = d.eAllContents(); it.hasNext();) {
      Object o = it.next();
      if (o instanceof Node && ((View) o).getElement() == e) {
        View v = (View) o;
        // a label or compartment of a shape of the same element (the Diagram's own element does not count)
        boolean sub = v.eContainer() instanceof View && !(v.eContainer() instanceof Diagram)
            && ((View) v.eContainer()).getElement() == e;
        if (!sub) {
          return v;
        }
      }
    }
    return null;
  }

  private static View node(Diagram d, EObject e, PreferencesHint hint) {
    // a lifeline's owner is its interaction; fragments, operands, comments and constraints sit in their container
    EObject owner = e instanceof Lifeline ? ((Lifeline) e).getInteraction() : e.eContainer();
    View ownerView = owner == null ? null : shape(d, owner);
    if (ownerView == null) {
      throw new IllegalArgumentException("its owner is not on the diagram (show it first)");
    }
    List<View> candidates = new ArrayList<>();
    for (Object c : ownerView.getChildren()) {
      if (c instanceof View && String.valueOf(((View) c).getType()).contains("Compartment")) {
        candidates.add((View) c);
      }
    }
    candidates.add(ownerView);
    for (View c : candidates) {
      String vid = UMLVisualIDRegistry.getNodeVisualID(c, e);
      if (vid != null && !vid.isEmpty()) {
        Node n = ViewService.createNode(c, e, vid, hint);
        if (n == null) {
          throw new IllegalStateException("Papyrus made no " + vid + " view in " + c.getType());
        }
        return n;
      }
    }
    throw new IllegalArgumentException("no container on " + ownerView.getType() + " takes a " + e.eClass().getName()
        + " (Papyrus' sequence diagram shows lifelines, combined fragments, operands, interaction uses, comments and"
        + " constraints as nodes, messages as edges)");
  }

  private static View edge(Diagram d, Message m, PreferencesHint hint) {
    View source = endView(d, m, true);
    View target = endView(d, m, false);
    String vid = UMLVisualIDRegistry.getLinkWithClassVisualID(m);
    if (vid == null || vid.isEmpty()) {
      throw new IllegalArgumentException("no edge kind for message sort " + m.getMessageSort());
    }
    // Papyrus' generated view provider takes an edge only when the semantic adapter also gives its element type (whose
    // semantic hint is the visual id), as GMF's connection creation hands it over
    IElementType type = UMLElementTypes.getElementType(vid);
    IAdaptable adapter = new IAdaptable() {
      @Override
      public <T> T getAdapter(Class<T> c) {
        if (c.isInstance(m)) {
          return c.cast(m);
        }
        if (type != null && c.isInstance(type)) {
          return c.cast(type);
        }
        return null;
      }
    };
    Edge e = (Edge) ViewService.getInstance().createEdge(adapter, d, vid, ViewUtil.APPEND, true, hint);
    if (e == null) {
      throw new IllegalStateException("Papyrus made no " + vid + " edge");
    }
    e.setSource(source);
    e.setTarget(target);
    return e;
  }

  private static View endView(Diagram d, Message m, boolean send) {
    Object end = send ? m.getSendEvent() : m.getReceiveEvent();
    if (!(end instanceof MessageOccurrenceSpecification) || ((MessageOccurrenceSpecification) end).getCovereds().isEmpty()) {
      throw new IllegalArgumentException((send ? "send" : "receive") + " end is no occurrence on a lifeline");
    }
    Lifeline l = ((MessageOccurrenceSpecification) end).getCovereds().get(0);
    View v = shape(d, l);
    if (v == null) {
      throw new IllegalArgumentException("lifeline " + l.getName() + " is not on the diagram (show it first)");
    }
    return v;
  }
}
