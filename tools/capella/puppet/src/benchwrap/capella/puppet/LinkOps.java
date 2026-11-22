// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;

import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;
import org.polarsys.capella.common.ef.ExecutionManager;
import org.polarsys.capella.common.helpers.TransactionHelper;
import org.polarsys.capella.core.data.capellacommon.AbstractState;
import org.polarsys.capella.core.data.capellacommon.CapabilityRealizationInvolvedElement;
import org.polarsys.capella.core.data.capellacommon.CapabilityRealizationInvolvement;
import org.polarsys.capella.core.data.capellacommon.CapellacommonFactory;
import org.polarsys.capella.core.data.capellacommon.FinalState;
import org.polarsys.capella.core.data.capellacommon.InitialPseudoState;
import org.polarsys.capella.core.data.capellacommon.Mode;
import org.polarsys.capella.core.data.capellacommon.Pseudostate;
import org.polarsys.capella.core.data.capellacommon.Region;
import org.polarsys.capella.core.data.capellacommon.State;
import org.polarsys.capella.core.data.capellacommon.StateTransition;
import org.polarsys.capella.core.data.capellacore.Involvement;
import org.polarsys.capella.core.data.cs.BlockArchitecture;
import org.polarsys.capella.core.data.cs.Component;
import org.polarsys.capella.core.data.ctx.Capability;
import org.polarsys.capella.core.data.ctx.CapabilityExploitation;
import org.polarsys.capella.core.data.ctx.CapabilityInvolvement;
import org.polarsys.capella.core.data.ctx.CtxFactory;
import org.polarsys.capella.core.data.ctx.Mission;
import org.polarsys.capella.core.data.ctx.MissionInvolvement;
import org.polarsys.capella.core.data.ctx.SystemComponent;
import org.polarsys.capella.core.data.fa.AbstractFunction;
import org.polarsys.capella.core.data.fa.ComponentExchange;
import org.polarsys.capella.core.data.fa.ComponentExchangeKind;
import org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation;
import org.polarsys.capella.core.data.fa.ComponentPort;
import org.polarsys.capella.core.data.fa.ComponentPortKind;
import org.polarsys.capella.core.data.fa.FaFactory;
import org.polarsys.capella.core.data.fa.FunctionalChain;
import org.polarsys.capella.core.data.fa.FunctionalExchange;
import org.polarsys.capella.core.data.fa.OrientationPortKind;
import org.polarsys.capella.core.data.interaction.AbstractCapability;
import org.polarsys.capella.core.data.interaction.AbstractFunctionAbstractCapabilityInvolvement;
import org.polarsys.capella.core.data.interaction.FunctionalChainAbstractCapabilityInvolvement;
import org.polarsys.capella.core.data.interaction.InteractionFactory;
import org.polarsys.capella.core.data.la.CapabilityRealization;
import org.polarsys.capella.core.data.oa.CommunicationMean;
import org.polarsys.capella.core.data.oa.Entity;
import org.polarsys.capella.core.data.oa.EntityOperationalCapabilityInvolvement;
import org.polarsys.capella.core.data.oa.OaFactory;
import org.polarsys.capella.core.data.oa.OperationalCapability;
import org.polarsys.capella.core.model.helpers.CapellaElementExt;
import org.polarsys.capella.core.model.helpers.ComponentExchangeExt;
import org.polarsys.capella.core.model.helpers.FunctionalExchangeExt;
import org.polarsys.capella.core.platform.sirius.ui.commands.CapellaDeleteCommand;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.HttpError;
import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * Model relations that are not a property: the ones Capella keeps as link elements (involvements, allocations) or as
 * many-valued references, and the exchanges and transitions its diagrams draw as edges. Each write is one EMF
 * {@link RecordingCommand} (unlink: Capella's own delete of the link element) on the session's command stack, so it is
 * one attributed, undoable change-feed entry like {@code /set}; nothing goes through a diagram.
 *
 * <pre>
 * POST /link   {relation: involves|allocates|available_in, source, target, dryRun?}
 * POST /unlink {relation, source, target, dryRun?}
 * POST /connect {kind: functional_exchange|component_exchange|transition, source, target, name?, trigger?, dryRun?}
 * </pre>
 *
 * Wrong metaclass pairs, pairs from different Arcadia layers and duplicates are refused (400, 409) before any change;
 * read-only resources with the 403 of {@link ResourceOps#checkWritable}. {@code dryRun} runs the same checks and
 * changes nothing (the assistant checks its plans that way).
 */
final class LinkOps {

  private LinkOps() {
  }

  /** A refusal with its own status (400 wrong pair, 409 duplicate or already linked elsewhere, 404 no such link). */
  static final class Refused extends HttpError {
    private static final long serialVersionUID = 1L;
    private final int status;

    Refused(int status, String message) {
      super(message);
      this.status = status;
    }

    @Override
    public int status() {
      return status;
    }

    @Override
    public Map<String, Object> body(String trace) {
      return Json.obj("error", getMessage(), "interactions", Ui.drainEvents());
    }
  }

  private static Refused bad(String message) {
    return new Refused(400, message);
  }

  // ------------------------------------------------------------------------------------------------------ link

  /** What a link would create: the owner that changes, the summary, and the change itself. */
  private static final class Plan {
    final EObject owner;
    final String summary;
    final Supplier<EObject> run;

    Plan(EObject owner, String summary, Supplier<EObject> run) {
      this.owner = owner;
      this.summary = summary;
      this.run = run;
    }
  }

  @SuppressWarnings("unchecked")
  static Object link(String aird, String body, boolean remove) {
    Session s = ModelService.session(aird);
    Map<String, Object> in = (Map<String, Object>) Json.parse(body);
    String relation = req(in, "relation");
    EObject src = ModelTree.find(s, req(in, "source"));
    EObject tgt = ModelTree.find(s, req(in, "target"));
    boolean dry = Boolean.TRUE.equals(in.get("dryRun"));
    sameLayer(src, tgt);
    if (remove) {
      return unlink(s, relation, src, tgt, dry);
    }
    Plan p;
    switch (relation) {
      case "involves":
        p = involves(src, tgt);
        break;
      case "allocates":
        p = allocates(src, tgt);
        break;
      case "available_in":
        p = availableIn(src, tgt);
        break;
      default:
        throw bad("unknown relation " + relation + " (involves, allocates, available_in)");
    }
    ResourceOps.checkWritable(s, p.owner, false);
    if (dry) {
      return Json.obj("ok", true, "dryRun", true, "relation", relation, "summary", p.summary);
    }
    long t = System.nanoTime();
    EObject[] made = new EObject[1];
    execute(s, p.summary, () -> made[0] = p.run.get());
    DiagramOps.changes++;
    ChangeFeed.annotate("summary", p.summary);
    ChangeFeed.annotateTarget(EcoreUtil.getID(src));
    ChangeFeed.flush();
    return Json.obj("ok", true, "relation", relation, "source", EcoreUtil.getID(src), "target", EcoreUtil.getID(tgt),
        "link", made[0] == null ? null : EcoreUtil.getID(made[0]), "linkType", made[0] == null ? null
            : made[0].eClass().getName(),
        "summary", p.summary, "version", ChangeFeed.version(EcoreUtil.getID(src)), "ms",
        (System.nanoTime() - t) / 1_000_000, "interactions", Ui.drainEvents());
  }

  private static Plan involves(EObject src, EObject tgt) {
    String what = "Involve " + label(tgt) + " in " + label(src);
    if (src instanceof AbstractCapability && tgt instanceof AbstractFunction) {
      AbstractCapability c = (AbstractCapability) src;
      AbstractFunction f = (AbstractFunction) tgt;
      if (c.getInvolvedAbstractFunctions().contains(f)) {
        throw duplicate(tgt, "is involved in", src);
      }
      return new Plan(c, what, () -> {
        AbstractFunctionAbstractCapabilityInvolvement l = InteractionFactory.eINSTANCE
            .createAbstractFunctionAbstractCapabilityInvolvement();
        c.getOwnedAbstractFunctionAbstractCapabilityInvolvements().add(l);
        l.setInvolved(f);
        return created(l);
      });
    }
    if (src instanceof AbstractCapability && tgt instanceof FunctionalChain) {
      AbstractCapability c = (AbstractCapability) src;
      FunctionalChain fc = (FunctionalChain) tgt;
      if (c.getInvolvedFunctionalChains().contains(fc)) {
        throw duplicate(tgt, "is involved in", src);
      }
      return new Plan(c, what, () -> {
        FunctionalChainAbstractCapabilityInvolvement l = InteractionFactory.eINSTANCE
            .createFunctionalChainAbstractCapabilityInvolvement();
        c.getOwnedFunctionalChainAbstractCapabilityInvolvements().add(l);
        l.setInvolved(fc);
        return created(l);
      });
    }
    if (src instanceof Capability && tgt instanceof SystemComponent) {
      Capability c = (Capability) src;
      SystemComponent sc = (SystemComponent) tgt;
      if (c.getInvolvedSystemComponents().contains(sc)) {
        throw duplicate(tgt, "is involved in", src);
      }
      return new Plan(c, what, () -> {
        CapabilityInvolvement l = CtxFactory.eINSTANCE.createCapabilityInvolvement();
        c.getOwnedCapabilityInvolvements().add(l);
        l.setInvolved(sc);
        return created(l);
      });
    }
    if (src instanceof OperationalCapability && tgt instanceof Entity) {
      OperationalCapability c = (OperationalCapability) src;
      Entity e = (Entity) tgt;
      if (involved(c.getOwnedEntityOperationalCapabilityInvolvements(), e)) {
        throw duplicate(tgt, "is involved in", src);
      }
      return new Plan(c, what, () -> {
        EntityOperationalCapabilityInvolvement l = OaFactory.eINSTANCE.createEntityOperationalCapabilityInvolvement();
        c.getOwnedEntityOperationalCapabilityInvolvements().add(l);
        l.setInvolved(e);
        return created(l);
      });
    }
    if (src instanceof CapabilityRealization && tgt instanceof CapabilityRealizationInvolvedElement) {
      CapabilityRealization c = (CapabilityRealization) src;
      CapabilityRealizationInvolvedElement e = (CapabilityRealizationInvolvedElement) tgt;
      if (involved(c.getOwnedCapabilityRealizationInvolvements(), e)) {
        throw duplicate(tgt, "is involved in", src);
      }
      return new Plan(c, what, () -> {
        CapabilityRealizationInvolvement l = CapellacommonFactory.eINSTANCE.createCapabilityRealizationInvolvement();
        c.getOwnedCapabilityRealizationInvolvements().add(l);
        l.setInvolved(e);
        return created(l);
      });
    }
    if (src instanceof Mission && tgt instanceof SystemComponent) {
      Mission m = (Mission) src;
      SystemComponent sc = (SystemComponent) tgt;
      if (m.getInvolvedSystemComponents().contains(sc)) {
        throw duplicate(tgt, "is involved in", src);
      }
      return new Plan(m, what, () -> {
        MissionInvolvement l = CtxFactory.eINSTANCE.createMissionInvolvement();
        m.getOwnedMissionInvolvements().add(l);
        l.setInvolved(sc);
        return created(l);
      });
    }
    if (src instanceof Mission && tgt instanceof Capability) {
      Mission m = (Mission) src;
      Capability c = (Capability) tgt;
      if (m.getExploitedCapabilities().contains(c)) {
        throw duplicate(tgt, "is exploited by", src);
      }
      return new Plan(m, "Let " + label(src) + " exploit " + label(tgt), () -> {
        CapabilityExploitation l = CtxFactory.eINSTANCE.createCapabilityExploitation();
        m.getOwnedCapabilityExploitations().add(l);
        l.setCapability(c);
        return created(l);
      });
    }
    throw bad("involves: " + type(src) + " cannot involve " + type(tgt) + " (a capability involves functions, "
        + "functional chains and, in its layer, actors/components or entities; a mission involves actors and "
        + "exploits capabilities)");
  }

  private static Plan allocates(EObject src, EObject tgt) {
    if (!(src instanceof Component) || !(tgt instanceof AbstractFunction)) {
      throw bad("allocates: the source is a component, actor or entity, the target a function (got " + type(src)
          + " → " + type(tgt) + ")");
    }
    Component c = (Component) src;
    AbstractFunction f = (AbstractFunction) tgt;
    if (!f.getOwnedFunctions().isEmpty()) {
      throw bad("allocates: " + label(f) + " has sub-functions; Capella allocates leaf functions only");
    }
    for (ComponentFunctionalAllocation a : c.getOwnedFunctionalAllocation()) {
      if (a.getTargetElement() == f) {
        throw duplicate(f, "is allocated to", c);
      }
    }
    for (EObject b : f.getAllocationBlocks()) {
      throw new Refused(409, label(f) + " is allocated to " + label(b) + " already (unlink that first)");
    }
    return new Plan(c, "Allocate " + label(f) + " to " + label(c), () -> {
      ComponentFunctionalAllocation a = FaFactory.eINSTANCE.createComponentFunctionalAllocation();
      c.getOwnedFunctionalAllocation().add(a);
      a.setSourceElement(c);
      a.setTargetElement(f);
      return created(a);
    });
  }

  @SuppressWarnings("unchecked")
  private static Plan availableIn(EObject src, EObject tgt) {
    if (!(tgt instanceof State)) {
      throw bad("available_in: the target is a mode or state (got " + type(tgt) + ")");
    }
    List<State> list;
    if (src instanceof AbstractCapability) {
      list = ((AbstractCapability) src).getAvailableInStates();
    } else if (src instanceof AbstractFunction) {
      list = ((AbstractFunction) src).getAvailableInStates();
    } else if (src instanceof FunctionalChain) {
      list = ((FunctionalChain) src).getAvailableInStates();
    } else {
      throw bad("available_in: the source is a capability, function or functional chain (got " + type(src) + ")");
    }
    State st = (State) tgt;
    if (list.contains(st)) {
      throw duplicate(src, "is available in", tgt);
    }
    return new Plan(src, "Make " + label(src) + " available in " + label(tgt), () -> {
      list.add(st);
      return null;
    });
  }

  private static Object unlink(Session s, String relation, EObject src, EObject tgt, boolean dry) {
    String summary = "Remove: " + label(src) + " " + relation.replace('_', ' ') + " " + label(tgt);
    EObject link = null;
    List<State> states = null;
    switch (relation) {
      case "involves":
        link = involvementOf(src, tgt);
        break;
      case "allocates":
        if (src instanceof Component) {
          for (ComponentFunctionalAllocation a : ((Component) src).getOwnedFunctionalAllocation()) {
            if (a.getTargetElement() == tgt) {
              link = a;
            }
          }
        }
        break;
      case "available_in":
        states = src instanceof AbstractCapability ? ((AbstractCapability) src).getAvailableInStates()
            : src instanceof AbstractFunction ? ((AbstractFunction) src).getAvailableInStates()
                : src instanceof FunctionalChain ? ((FunctionalChain) src).getAvailableInStates() : null;
        if (states != null && !states.contains(tgt)) {
          states = null;
        }
        break;
      default:
        throw bad("unknown relation " + relation + " (involves, allocates, available_in)");
    }
    if (link == null && states == null) {
      throw new Refused(404, "no such link: " + label(src) + " " + relation + " " + label(tgt));
    }
    ResourceOps.checkWritable(s, src, false);
    if (dry) {
      return Json.obj("ok", true, "dryRun", true, "relation", relation, "summary", summary);
    }
    long t = System.nanoTime();
    String removed = link == null ? null : EcoreUtil.getID(link);
    if (link != null) {
      // Capella's own delete: it also removes what shows the link (a CC's involvement edge)
      List<EObject> sel = List.of(link);
      ExecutionManager em = TransactionHelper.getExecutionManager(sel);
      Command cmd = new CapellaDeleteCommand(em, sel, true, false, true);
      if (!cmd.canExecute()) {
        throw new IllegalStateException("Capella refused to delete the " + link.eClass().getName());
      }
      s.getTransactionalEditingDomain().getCommandStack().execute(cmd);
    } else {
      List<State> l = states;
      execute(s, summary, () -> l.remove(tgt));
    }
    DiagramOps.changes++;
    ChangeFeed.annotate("summary", summary);
    ChangeFeed.annotateTarget(EcoreUtil.getID(src));
    ChangeFeed.flush();
    return Json.obj("ok", true, "relation", relation, "source", EcoreUtil.getID(src), "target", EcoreUtil.getID(tgt),
        "removed", removed, "summary", summary, "ms", (System.nanoTime() - t) / 1_000_000, "interactions",
        Ui.drainEvents());
  }

  /** The involvement (or exploitation) element that links src to tgt, or null. */
  private static EObject involvementOf(EObject src, EObject tgt) {
    if (src instanceof Mission && tgt instanceof Capability) {
      for (CapabilityExploitation x : ((Mission) src).getOwnedCapabilityExploitations()) {
        if (x.getCapability() == tgt) {
          return x;
        }
      }
      return null;
    }
    for (EObject c : src.eContents()) {
      if (c instanceof Involvement && ((Involvement) c).getInvolved() == tgt) {
        return c;
      }
    }
    return null;
  }

  private static boolean involved(List<? extends Involvement> links, EObject e) {
    return links.stream().anyMatch(l -> l.getInvolved() == e);
  }

  // --------------------------------------------------------------------------------------------------- connect

  @SuppressWarnings("unchecked")
  static Object connect(String aird, String body) {
    Session s = ModelService.session(aird);
    Map<String, Object> in = (Map<String, Object>) Json.parse(body);
    String kind = req(in, "kind");
    EObject src = ModelTree.find(s, req(in, "source"));
    EObject tgt = ModelTree.find(s, req(in, "target"));
    String name = in.get("name") == null ? null : String.valueOf(in.get("name"));
    String trigger = in.get("trigger") == null ? null : String.valueOf(in.get("trigger"));
    boolean dry = Boolean.TRUE.equals(in.get("dryRun"));
    sameLayer(src, tgt);
    Plan p;
    switch (kind) {
      case "functional_exchange":
        p = functionalExchange(s, src, tgt, name);
        break;
      case "component_exchange":
        p = componentExchange(s, src, tgt, name);
        break;
      case "transition":
        p = transition(s, src, tgt, name, trigger);
        break;
      default:
        throw bad("unknown kind " + kind + " (functional_exchange, component_exchange, transition)");
    }
    if (dry) {
      return Json.obj("ok", true, "dryRun", true, "kind", kind, "summary", p.summary);
    }
    long t = System.nanoTime();
    EObject[] made = new EObject[1];
    execute(s, p.summary, () -> made[0] = p.run.get());
    DiagramOps.changes++;
    String id = EcoreUtil.getID(made[0]);
    List<Object> ends = new ArrayList<>();
    if (made[0] instanceof FunctionalExchange) {
      FunctionalExchange fe = (FunctionalExchange) made[0];
      ends.add(EcoreUtil.getID(fe.getSource()));
      ends.add(EcoreUtil.getID(fe.getTarget()));
    } else if (made[0] instanceof ComponentExchange) {
      ComponentExchange ce = (ComponentExchange) made[0];
      ends.add(EcoreUtil.getID(ce.getSource()));
      ends.add(EcoreUtil.getID(ce.getTarget()));
    }
    ChangeFeed.annotate("summary", p.summary);
    ChangeFeed.annotateTarget(id);
    ChangeFeed.flush();
    return Json.obj("ok", true, "kind", kind, "id", id, "type", made[0].eClass().getName(), "name",
        DiagramOps.semanticName(made[0]), "source", EcoreUtil.getID(src), "target", EcoreUtil.getID(tgt), "ports", ends,
        "container", EcoreUtil.getID(made[0].eContainer()), "summary", p.summary, "version", ChangeFeed.version(id),
        "ms", (System.nanoTime() - t) / 1_000_000, "interactions", Ui.drainEvents());
  }

  private static Plan functionalExchange(Session s, EObject src, EObject tgt, String name) {
    if (!(src instanceof AbstractFunction) || !(tgt instanceof AbstractFunction)) {
      throw bad("functional_exchange: source and target are functions (got " + type(src) + " → " + type(tgt) + ")");
    }
    AbstractFunction a = (AbstractFunction) src;
    AbstractFunction b = (AbstractFunction) tgt;
    if (a == b) {
      throw bad("functional_exchange: source and target are the same function");
    }
    for (AbstractFunction f : List.of(a, b)) {
      if (!f.getOwnedFunctions().isEmpty()) {
        throw bad("functional_exchange: " + label(f) + " has sub-functions; exchanges connect leaf functions");
      }
    }
    if (name != null && !name.isEmpty()) {
      for (EObject o : a.getOutgoing()) {
        if (o instanceof FunctionalExchange && name.equals(((FunctionalExchange) o).getName())
            && FunctionalExchangeExt.getTargetFunction((FunctionalExchange) o) == b) {
          throw new Refused(409, label(a) + " sends a functional exchange “" + name + "” to " + label(b) + " already ("
              + EcoreUtil.getID(o) + ")");
        }
      }
    }
    ResourceOps.checkWritable(s, a, false);
    ResourceOps.checkWritable(s, b, false);
    AbstractFunction container = FunctionalExchangeExt.getDefaultContainer(a, b);
    ResourceOps.checkWritable(s, container, false);
    return new Plan(container, "Create functional exchange " + quoted(name) + "from " + label(a) + " to " + label(b),
        () -> {
          // Capella's helper: an output port on the source, an input port on the target, the exchange in the common
          // ancestor function (as the diagram tool does)
          FunctionalExchange fe = FunctionalExchangeExt.createFunctionalExchange(a, b);
          if (name != null && !name.isEmpty()) {
            fe.setName(name);
          }
          return fe;
        });
  }

  private static Plan componentExchange(Session s, EObject src, EObject tgt, String name) {
    if (!(src instanceof Component) || !(tgt instanceof Component)) {
      throw bad("component_exchange: source and target are components, actors or entities (got " + type(src) + " → "
          + type(tgt) + ")");
    }
    if (src == tgt) {
      throw bad("component_exchange: source and target are the same component");
    }
    Component a = (Component) src;
    Component b = (Component) tgt;
    if ((a instanceof Entity) != (b instanceof Entity)) {
      throw bad("component_exchange: an entity connects to entities only");
    }
    if (a.getRepresentingParts().isEmpty() || b.getRepresentingParts().isEmpty()) {
      throw bad("component_exchange: " + label(a.getRepresentingParts().isEmpty() ? a : b) + " has no part (it is not "
          + "used in the architecture)");
    }
    ResourceOps.checkWritable(s, a, false);
    ResourceOps.checkWritable(s, b, false);
    return new Plan(a, "Create component exchange " + quoted(name) + "from " + label(a) + " to " + label(b), () -> {
      ComponentExchange ce;
      if (a instanceof Entity) { // OA: a communication mean between the entities themselves, no ports
        CommunicationMean cm = OaFactory.eINSTANCE.createCommunicationMean();
        cm.setSource((Entity) a);
        cm.setTarget((Entity) b);
        ce = cm;
      } else { // as Capella's architecture blank tool: a flow port out on the source, in on the target
        ComponentPort out = port(a, OrientationPortKind.OUT);
        ComponentPort inp = port(b, OrientationPortKind.IN);
        ce = FaFactory.eINSTANCE.createComponentExchange();
        ce.setKind(ComponentExchangeKind.FLOW);
        ce.setSource(out);
        ce.setTarget(inp);
      }
      ComponentExchangeExt.attachToDefaultContainer(ce);
      if (ce.eContainer() == null) {
        a.getOwnedComponentExchanges().add(ce);
      }
      CapellaElementExt.creationService(ce);
      if (name != null && !name.isEmpty()) {
        ce.setName(name);
      }
      return ce;
    });
  }

  private static ComponentPort port(Component c, OrientationPortKind orientation) {
    ComponentPort p = FaFactory.eINSTANCE.createComponentPort();
    c.getOwnedFeatures().add(p);
    p.setKind(ComponentPortKind.FLOW);
    p.setOrientation(orientation);
    CapellaElementExt.creationService(p);
    return p;
  }

  private static Plan transition(Session s, EObject src, EObject tgt, String name, String trigger) {
    if (!(src instanceof AbstractState) || !(tgt instanceof AbstractState)) {
      throw bad("transition: source and target are states, modes or pseudo states (got " + type(src) + " → "
          + type(tgt) + ")");
    }
    if (!(src.eContainer() instanceof Region) || src.eContainer() != tgt.eContainer()) {
      throw bad("transition: " + label(src) + " and " + label(tgt) + " are not in the same region");
    }
    if (src instanceof FinalState) {
      throw bad("transition: a final state has no outgoing transitions");
    }
    if (tgt instanceof InitialPseudoState) {
      throw bad("transition: an initial pseudo state has no incoming transitions");
    }
    if (!(src instanceof Pseudostate) && !(tgt instanceof Pseudostate) && !(src instanceof FinalState)
        && !(tgt instanceof FinalState) && (src instanceof Mode) != (tgt instanceof Mode)) {
      throw bad("transition: a mode connects to modes, a state to states (" + label(src) + " → " + label(tgt) + ")");
    }
    Region r = (Region) src.eContainer();
    for (StateTransition x : r.getOwnedTransitions()) {
      if (x.getSource() == src && x.getTarget() == tgt && java.util.Objects.equals(blank(x.getTriggerDescription()),
          blank(trigger)) && java.util.Objects.equals(blank(x.getName()), blank(name))) {
        throw new Refused(409, "a transition from " + label(src) + " to " + label(tgt)
            + (blank(trigger) == null ? "" : " on “" + trigger + "”") + " exists already (" + EcoreUtil.getID(x) + ")");
      }
    }
    ResourceOps.checkWritable(s, r, false);
    return new Plan(r, "Create transition from " + label(src) + " to " + label(tgt)
        + (blank(trigger) == null ? "" : " on “" + trigger + "”"), () -> {
          StateTransition t = CapellacommonFactory.eINSTANCE.createStateTransition();
          r.getOwnedTransitions().add(t);
          t.setSource((AbstractState) src);
          t.setTarget((AbstractState) tgt);
          CapellaElementExt.creationService(t);
          if (blank(name) != null) {
            t.setName(name);
          }
          if (blank(trigger) != null) {
            t.setTriggerDescription(trigger); // what the mode/state machine diagram shows as the trigger
          }
          return t;
        });
  }

  // ---------------------------------------------------------------------------------------------------- helpers

  private static void execute(Session s, String label, Runnable r) {
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    domain.getCommandStack().execute(new RecordingCommand(domain, label) {
      @Override
      protected void doExecute() {
        r.run();
      }
    });
  }

  private static EObject created(EObject o) {
    CapellaElementExt.creationService(o);
    return o;
  }

  /** Both ends in the same Arcadia layer (System Analysis, Logical Architecture, ...); links across layers are traces. */
  private static void sameLayer(EObject a, EObject b) {
    BlockArchitecture la = layer(a);
    BlockArchitecture lb = layer(b);
    if (la != null && lb != null && la != lb) {
      throw bad(label(a) + " is in " + la.getName() + ", " + label(b) + " in " + lb.getName()
          + ": both ends must be in the same layer");
    }
  }

  private static BlockArchitecture layer(EObject o) {
    for (EObject c = o; c != null; c = c.eContainer()) {
      if (c instanceof BlockArchitecture) {
        return (BlockArchitecture) c;
      }
    }
    return null;
  }

  private static Refused duplicate(EObject a, String how, EObject b) {
    return new Refused(409, label(a) + " " + how + " " + label(b) + " already");
  }

  private static String req(Map<String, Object> in, String key) {
    Object v = in.get(key);
    if (v == null || String.valueOf(v).isEmpty()) {
      throw new IllegalArgumentException("missing field: " + key);
    }
    return String.valueOf(v);
  }

  private static String blank(String s) {
    return s == null || s.isBlank() ? null : s;
  }

  private static String quoted(String name) {
    return blank(name) == null ? "" : "“" + name + "” ";
  }

  private static String type(EObject o) {
    return o.eClass().getName();
  }

  static String label(EObject o) {
    String n = DiagramOps.semanticName(o);
    return o.eClass().getName() + (n == null || n.isEmpty() ? "" : " “" + n + "”");
  }
}
