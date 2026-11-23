// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.DDiagramElement;
import org.eclipse.sirius.diagram.DSemanticDiagram;
import org.polarsys.capella.core.data.capellacore.CapellaElement;
import org.polarsys.capella.core.data.capellacore.CapellacoreFactory;
import org.polarsys.capella.core.data.capellacore.Constraint;
import org.polarsys.capella.core.data.information.AbstractInstance;
import org.polarsys.capella.core.data.information.datavalue.DatavalueFactory;
import org.polarsys.capella.core.data.information.datavalue.OpaqueExpression;
import org.polarsys.capella.core.data.interaction.AbstractFragment;
import org.polarsys.capella.core.data.interaction.CombinedFragment;
import org.polarsys.capella.core.data.interaction.Execution;
import org.polarsys.capella.core.data.interaction.ExecutionEnd;
import org.polarsys.capella.core.data.interaction.FragmentEnd;
import org.polarsys.capella.core.data.interaction.InstanceRole;
import org.polarsys.capella.core.data.interaction.InteractionFragment;
import org.polarsys.capella.core.data.interaction.InteractionOperand;
import org.polarsys.capella.core.data.interaction.InteractionPackage;
import org.polarsys.capella.core.data.interaction.InteractionState;
import org.polarsys.capella.core.data.interaction.InteractionUse;
import org.polarsys.capella.core.data.interaction.MessageEnd;
import org.polarsys.capella.core.data.interaction.MessageKind;
import org.polarsys.capella.core.data.interaction.Scenario;
import org.polarsys.capella.core.data.interaction.SequenceMessage;
import org.polarsys.capella.core.data.interaction.StateFragment;
import org.polarsys.capella.core.data.interaction.TimeLapse;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * A scenario as a step outline: the projection of Capella's ordered semantic lists (instance roles = lifeline order,
 * interaction fragments = time order) into rows. Read only. The graphical layout of a scenario diagram is derived from
 * exactly these lists (the odesign's endsOrdering / instanceRolesOrdering), so the outline is the scenario itself, not
 * a reading of the picture.
 *
 * Rows: message, state (state / mode / function on a lifeline), end (an execution closing without a reply), open /
 * operand / close (combined fragments), ref (interaction use). Every row carries its semantic id and the diagram
 * views showing it; {@code unmapped} lists anything the projection did not consume (fidelity check).
 */
final class ScenarioOps {

  private ScenarioOps() {
  }

  /**
   * {@code POST /scenarioCondition {id, which: pre|post|guard, text}}: a scenario's pre- or postcondition, or an
   * interaction operand's guard, as Capella keeps them: a {@link Constraint} owned by the element (ownedConstraints)
   * with an {@link OpaqueExpression} (bodies = [text], languages = [capella:linkedText], as IFE's guards), referenced by
   * preCondition / postCondition / guard. An existing constraint the element owns is rewritten; an empty text removes
   * it. One {@link RecordingCommand}: one attributed, undoable change-feed entry. /set cannot do this (containment).
   */
  @SuppressWarnings("unchecked")
  static Object condition(String aird, String body) {
    Session s = ModelService.session(aird);
    Map<String, Object> in = (Map<String, Object>) Json.parse(body);
    Object idv = in.get("id");
    Object wv = in.get("which");
    if (!(idv instanceof String) || !(wv instanceof String)) {
      throw new LinkOps.Refused(400, "give id (a scenario or an interaction operand) and which (pre, post or guard)");
    }
    String which = (String) wv;
    String text = in.get("text") == null ? "" : String.valueOf(in.get("text"));
    EObject o = ModelTree.find(s, (String) idv);
    EReference ref;
    if (o instanceof Scenario && "pre".equals(which)) {
      ref = InteractionPackage.Literals.SCENARIO__PRE_CONDITION;
    } else if (o instanceof Scenario && "post".equals(which)) {
      ref = InteractionPackage.Literals.SCENARIO__POST_CONDITION;
    } else if (o instanceof InteractionOperand && "guard".equals(which)) {
      ref = InteractionPackage.Literals.INTERACTION_OPERAND__GUARD;
    } else {
      throw new LinkOps.Refused(400, "which=" + which + " does not apply to a " + o.eClass().getName()
          + " (a scenario has pre and post, an interaction operand a guard)");
    }
    ResourceOps.checkWritable(s, o, false);
    String what = "pre".equals(which) ? "precondition" : "post".equals(which) ? "postcondition" : "guard";
    String summary = (text.isEmpty() ? "Remove the " + what + " of " : "Set the " + what + " of ") + LinkOps.label(o)
        + (text.isEmpty() ? "" : " to “" + ChangeFeed.text(text, DiagramOps::semanticName) + "”");
    long t = System.nanoTime();
    Constraint[] made = new Constraint[1];
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    domain.getCommandStack().execute(new RecordingCommand(domain, summary) {
      @Override
      protected void doExecute() {
        Object cur = o.eGet(ref);
        Constraint c = cur instanceof Constraint && ((Constraint) cur).eContainer() == o ? (Constraint) cur : null;
        if (text.isEmpty()) {
          o.eSet(ref, null);
          if (c != null) {
            EcoreUtil.delete(c, true);
          }
          return;
        }
        if (c == null) {
          c = CapellacoreFactory.eINSTANCE.createConstraint();
          ((CapellaElement) o).getOwnedConstraints().add(c);
          o.eSet(ref, c);
        }
        OpaqueExpression oe = c.getOwnedSpecification() instanceof OpaqueExpression
            ? (OpaqueExpression) c.getOwnedSpecification() : null;
        if (oe == null) {
          oe = DatavalueFactory.eINSTANCE.createOpaqueExpression();
          c.setOwnedSpecification(oe);
        }
        oe.getBodies().clear();
        oe.getBodies().add(text);
        oe.getLanguages().clear();
        oe.getLanguages().add("capella:linkedText");
        made[0] = c;
      }
    });
    DiagramOps.changes++;
    ChangeFeed.annotate("summary", summary);
    ChangeFeed.annotateTarget(EcoreUtil.getID(o));
    ChangeFeed.flush();
    return Json.obj("ok", true, "id", EcoreUtil.getID(o), "which", which, "constraint",
        made[0] == null ? null : EcoreUtil.getID(made[0]), "text", constraint((EObject) o.eGet(ref)), "summary", summary,
        "ms", (System.nanoTime() - t) / 1_000_000, "interactions", Ui.drainEvents());
  }

  static Object outline(String aird, String rep) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    EObject t = d instanceof DSemanticDiagram ? ((DSemanticDiagram) d).getTarget() : null;
    if (!(t instanceof Scenario)) {
      throw new IllegalArgumentException("not a scenario diagram: " + d.getName());
    }
    return outline((Scenario) t, d);
  }

  static Object outline(Scenario sc, DDiagram d) {
    // semantic id -> view uids on this diagram (several for e.g. a lifeline's header and its line)
    Map<String, List<String>> views = new HashMap<>();
    if (d != null) {
      for (DDiagramElement e : d.getDiagramElements()) {
        EObject tg = e.getTarget();
        if (tg != null) {
          views.computeIfAbsent(EcoreUtil.getID(tg), k -> new ArrayList<>()).add(e.getUid());
        }
      }
    }

    Map<InstanceRole, Integer> lane = new IdentityHashMap<>();
    List<Object> lifelines = new ArrayList<>();
    for (InstanceRole ir : sc.getOwnedInstanceRoles()) {
      lane.put(ir, lifelines.size());
      AbstractInstance inst = ir.getRepresentedInstance();
      EObject type = inst == null ? null : inst.getAbstractType();
      String irName = name(ir);
      lifelines.add(Json.obj("index", lifelines.size(), "id", ir.getId(), "name",
          irName != null && !irName.isEmpty() ? irName : name(inst), "instance", ref(inst), "type", ref(type), "views",
          views.get(ir.getId())));
    }

    // time lapses (executions, state fragments, combined fragments, interaction uses) by their start / finish
    Map<InteractionFragment, List<TimeLapse>> starting = new IdentityHashMap<>();
    Map<InteractionFragment, List<TimeLapse>> finishing = new IdentityHashMap<>();
    for (TimeLapse tl : sc.getOwnedTimeLapses()) {
      if (tl.getStart() != null) {
        starting.computeIfAbsent(tl.getStart(), k -> new ArrayList<>()).add(tl);
      }
      if (tl.getFinish() != null) {
        finishing.computeIfAbsent(tl.getFinish(), k -> new ArrayList<>()).add(tl);
      }
    }
    Map<InteractionOperand, CombinedFragment> operandOf = new IdentityHashMap<>();
    for (TimeLapse tl : sc.getOwnedTimeLapses()) {
      if (tl instanceof CombinedFragment) {
        for (InteractionOperand op : ((CombinedFragment) tl).getReferencedOperands()) {
          operandOf.put(op, (CombinedFragment) tl);
        }
      }
    }

    List<Object> rows = new ArrayList<>();
    Map<SequenceMessage, Map<String, Object>> msgRow = new IdentityHashMap<>();
    java.util.Set<EObject> seen = java.util.Collections.newSetFromMap(new IdentityHashMap<>());
    int depth = 0;
    for (InteractionFragment f : sc.getOwnedInteractionFragments()) {
      seen.add(f);
      if (f instanceof MessageEnd) {
        SequenceMessage m = ((MessageEnd) f).getMessage();
        boolean sending = m != null && m.getSendingEnd() == f;
        boolean found = m != null && m.getReceivingEnd() == f && m.getSendingEnd() == null;
        if (sending || found) {
          Map<String, Object> row = message(m, lane, views);
          row.put("depth", depth);
          rows.add(row);
          msgRow.put(m, row);
          seen.add(m);
        } else if (m != null && msgRow.containsKey(m)) {
          // receiving end: an async message whose arrival is not right after its sending is a crossing
          Object last = rows.isEmpty() ? null : rows.get(rows.size() - 1);
          if (last != msgRow.get(m)) {
            msgRow.get(m).put("arrivesAfter", rows.size() - 1);
          }
        }
      } else if (f instanceof InteractionOperand) {
        CombinedFragment cf = operandOf.get(f);
        rows.add(Json.obj("k", "operand", "id", ((InteractionOperand) f).getId(), "of", cf == null ? null : cf.getId(),
            "guard", constraint(((InteractionOperand) f).getGuard()), "depth", depth - 1, "views",
            views.get(((InteractionOperand) f).getId())));
      }
      for (TimeLapse tl : starting.getOrDefault(f, List.of())) {
        seen.add(tl);
        if (tl instanceof CombinedFragment) {
          CombinedFragment cf = (CombinedFragment) tl;
          rows.add(Json.obj("k", "open", "id", cf.getId(), "op", cf.getOperator().getName().toLowerCase(), "name",
              name(cf), "covers", covers(f, lane), "depth", depth, "views", views.get(cf.getId())));
          depth++;
        } else if (tl instanceof InteractionUse) {
          InteractionUse iu = (InteractionUse) tl;
          rows.add(Json.obj("k", "ref", "id", iu.getId(), "name", name(iu), "scenario", ref(iu.getReferencedScenario()),
              "covers", covers(f, lane), "depth", depth, "views", views.get(iu.getId())));
        } else if (tl instanceof StateFragment) {
          StateFragment sf = (StateFragment) tl;
          EObject what = sf.getRelatedAbstractFunction() != null ? sf.getRelatedAbstractFunction()
              : sf.getRelatedAbstractState();
          InstanceRole ir = f instanceof InteractionState ? ((InteractionState) f).getCovered() : null;
          rows.add(Json.obj("k", "state", "id", sf.getId(), "kind",
              what == null ? null : what.eClass().getName().replace("Abstract", ""), "what", ref(what), "lifeline",
              ir == null ? null : lane.get(ir), "depth", depth, "views", views.get(sf.getId())));
        } else if (tl instanceof Execution) {
          Execution ex = (Execution) tl;
          Integer on = ex.getCovered() == null ? null : lane.get(ex.getCovered());
          Map<String, Object> row = f instanceof MessageEnd ? msgRow.get(((MessageEnd) f).getMessage()) : null;
          if (row != null) {
            @SuppressWarnings("unchecked")
            List<Object> opens = (List<Object>) row.computeIfAbsent("opens", k -> new ArrayList<>());
            opens.add(Json.obj("execution", ex.getId(), "lifeline", on, "views", views.get(ex.getId())));
          } else {
            rows.add(Json.obj("k", "start", "id", ex.getId(), "lifeline", on, "depth", depth, "views",
                views.get(ex.getId())));
          }
        }
      }
      for (TimeLapse tl : finishing.getOrDefault(f, List.of())) {
        if (tl instanceof CombinedFragment) {
          depth = Math.max(0, depth - 1);
          rows.add(Json.obj("k", "close", "id", tl.getId(), "depth", depth));
        } else if (tl instanceof Execution) {
          Execution ex = (Execution) tl;
          Integer on = ex.getCovered() == null ? null : lane.get(ex.getCovered());
          if (f instanceof MessageEnd && ((MessageEnd) f).getMessage() != null) {
            // closed by a reply: link the reply to the call that opened this execution
            SequenceMessage reply = ((MessageEnd) f).getMessage();
            InteractionFragment start = ex.getStart();
            if (start instanceof MessageEnd && msgRow.containsKey(reply)) {
              SequenceMessage call = ((MessageEnd) start).getMessage();
              if (call != null && msgRow.containsKey(call)) {
                msgRow.get(reply).put("returnsTo", call.getId());
              }
            }
            Map<String, Object> row = msgRow.get(reply);
            if (row != null) {
              @SuppressWarnings("unchecked")
              List<Object> closes = (List<Object>) row.computeIfAbsent("closes", k -> new ArrayList<>());
              closes.add(Json.obj("execution", ex.getId(), "lifeline", on));
            }
          } else if (f instanceof ExecutionEnd) {
            rows.add(Json.obj("k", "end", "id", ex.getId(), "lifeline", on, "depth", depth));
          }
        }
      }
      if (f instanceof FragmentEnd || f instanceof ExecutionEnd || f instanceof InteractionState) {
        // markers: consumed through their time lapse
        AbstractFragment af = f instanceof FragmentEnd ? ((FragmentEnd) f).getAbstractFragment() : null;
        if (af != null) {
          seen.add(af);
        }
      }
    }

    List<Object> unmapped = new ArrayList<>();
    for (SequenceMessage m : sc.getOwnedMessages()) {
      if (!seen.contains(m)) {
        unmapped.add(Json.obj("id", m.getId(), "what", "message", "name", name(m)));
      }
    }
    for (TimeLapse tl : sc.getOwnedTimeLapses()) {
      if (!seen.contains(tl)) {
        unmapped.add(Json.obj("id", tl.getId(), "what", tl.eClass().getName(), "name", name(tl)));
      }
    }

    int reps = 0;
    for (Object r : rows) {
      if ("message".equals(((Map<?, ?>) r).get("k"))) {
        reps++;
      }
    }
    return Json.obj("id", sc.getId(), "name", sc.getName(), "kind", sc.getKind().getName(), "diagram",
        d == null ? null : d.getUid(), "precondition", constraint(sc.getPreCondition()), "postcondition",
        constraint(sc.getPostCondition()), "lifelines", lifelines, "rows", rows, "messages", reps, "unmapped",
        unmapped);
  }

  private static Map<String, Object> message(SequenceMessage m, Map<InstanceRole, Integer> lane,
      Map<String, List<String>> views) {
    Map<String, Object> row = new LinkedHashMap<>();
    row.put("k", "message");
    row.put("id", m.getId());
    row.put("name", m.getName());
    row.put("kind", kind(m.getKind()));
    row.put("from", end(m.getSendingEnd(), lane));
    row.put("to", end(m.getReceivingEnd(), lane));
    row.put("exchange", ref(m.getInvokedOperation()));
    List<Object> items = new ArrayList<>();
    m.getExchangedItems().forEach(i -> items.add(ref(i)));
    row.put("items", items);
    row.put("views", views.get(m.getId()));
    return row;
  }

  private static String kind(MessageKind k) {
    switch (k) {
    case SYNCHRONOUS_CALL:
      return "call";
    case ASYNCHRONOUS_CALL:
      return "async";
    case REPLY:
      return "reply";
    case CREATE:
      return "create";
    case DELETE:
      return "delete";
    case TIMER:
      return "timer";
    default:
      return "unset";
    }
  }

  private static Integer end(MessageEnd e, Map<InstanceRole, Integer> lane) {
    return e == null || e.getCovered() == null ? null : lane.get(e.getCovered());
  }

  private static List<Object> covers(InteractionFragment f, Map<InstanceRole, Integer> lane) {
    List<Object> out = new ArrayList<>();
    for (InstanceRole ir : f.getCoveredInstanceRoles()) {
      if (lane.containsKey(ir)) {
        out.add(lane.get(ir));
      }
    }
    return out;
  }

  static Object ref(EObject o) {
    if (o == null) {
      return null;
    }
    return Json.obj("id", EcoreUtil.getID(o), "name", name(o), "type", o.eClass().getName());
  }

  static String name(EObject o) {
    if (o == null) {
      return null;
    }
    EStructuralFeature f = o.eClass().getEStructuralFeature("name");
    Object v = f == null ? null : o.eGet(f);
    return v instanceof String ? (String) v : null;
  }

  /** The text of a guard / pre / post condition: its opaque expression bodies, else the constraint's name. */
  static String constraint(EObject c) {
    if (c == null) {
      return null;
    }
    EStructuralFeature sf = c.eClass().getEStructuralFeature("ownedSpecification");
    Object spec = sf == null ? null : c.eGet(sf);
    if (spec instanceof EObject) {
      EStructuralFeature bf = ((EObject) spec).eClass().getEStructuralFeature("bodies");
      Object bodies = bf == null ? null : ((EObject) spec).eGet(bf);
      if (bodies instanceof List && !((List<?>) bodies).isEmpty()) {
        StringBuilder sb = new StringBuilder();
        for (Object b : (List<?>) bodies) {
          if (sb.length() > 0) {
            sb.append('\n');
          }
          sb.append(b);
        }
        return sb.toString();
      }
    }
    String n = name(c);
    return n == null || n.isEmpty() ? null : n;
  }
}
