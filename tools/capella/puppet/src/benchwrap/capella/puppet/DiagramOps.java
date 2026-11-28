// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.core.commands.operations.IOperationHistory;
import org.eclipse.core.commands.operations.IUndoContext;
import org.eclipse.core.commands.operations.ObjectUndoContext;
import org.eclipse.core.commands.operations.IUndoableOperation;
import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.workspace.IWorkspaceCommandStack;
import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.common.command.CommandStack;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.gmf.runtime.notation.Bounds;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.Edge;
import org.eclipse.gmf.runtime.notation.IdentityAnchor;
import org.eclipse.gmf.runtime.notation.LayoutConstraint;
import org.eclipse.gmf.runtime.notation.Node;
import org.eclipse.gmf.runtime.notation.RelativeBendpoints;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.sirius.business.api.dialect.DialectManager;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.DDiagramElement;
import org.eclipse.sirius.diagram.DDiagramElementContainer;
import org.eclipse.sirius.diagram.DEdge;
import org.eclipse.sirius.diagram.DNode;
import org.eclipse.sirius.diagram.EdgeTarget;
import org.eclipse.sirius.diagram.business.api.componentization.DiagramComponentizationManager;
import org.eclipse.sirius.diagram.business.api.query.ContainerCreationDescriptionQuery;
import org.eclipse.sirius.diagram.business.api.query.EdgeCreationDescriptionQuery;
import org.eclipse.sirius.diagram.business.api.query.NodeCreationDescriptionQuery;
import org.eclipse.sirius.diagram.business.api.refresh.CanonicalSynchronizer;
import org.eclipse.sirius.diagram.business.api.refresh.CanonicalSynchronizerFactory;
import org.eclipse.sirius.diagram.description.DiagramElementMapping;
import org.eclipse.sirius.diagram.description.tool.ContainerCreationDescription;
import org.eclipse.sirius.diagram.description.tool.DeleteElementDescription;
import org.eclipse.sirius.diagram.description.tool.DirectEditLabel;
import org.eclipse.sirius.diagram.description.tool.EdgeCreationDescription;
import org.eclipse.sirius.diagram.description.tool.NodeCreationDescription;
import org.eclipse.sirius.diagram.tools.api.command.DiagramCommandFactoryService;
import org.eclipse.sirius.diagram.tools.api.command.IDiagramCommandFactory;
import org.eclipse.sirius.diagram.ui.business.api.view.SiriusGMFHelper;
import org.eclipse.sirius.viewpoint.SiriusPlugin; // Capella 5.1 (Sirius 6.5)
import org.eclipse.sirius.viewpoint.description.tool.AbstractToolDescription;
import org.eclipse.sirius.viewpoint.description.tool.ToolDescription;
import org.polarsys.capella.common.ef.ExecutionManager;
import org.polarsys.capella.common.helpers.TransactionHelper;
import org.polarsys.capella.core.platform.sirius.ui.commands.CapellaDeleteCommand;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/** Diagram-level operations: inspect elements/tools, run palette tools, delete, undo, save. UI thread only. */
final class DiagramOps {

  static final HeadlessCallBack CALLBACK = new HeadlessCallBack();

  /**
   * No editors are open, so nothing refreshes diagrams after a model change (desktop Capella relies on open editors).
   * The puppet owns this: every mutation bumps {@link #changes}; a diagram is refreshed lazily before it is mutated,
   * rendered or inspected if it is older than the last change.
   */
  static long changes = 0;
  static final boolean SIRIUS_ARRANGE = Boolean.getBoolean("puppet.siriusArrange");
  private static final Map<String, Long> refreshedAt = new HashMap<>();

  static void ensureFresh(Session s, DDiagram d) {
    Long at = refreshedAt.get(d.getUid());
    if (at == null || at < changes) {
      Diagram gmf = SiriusGMFHelper.getGmfDiagram(d);
      TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
      domain.getCommandStack().execute(new RecordingCommand(domain, "puppet: refresh+sync") {
        @Override
        protected void doExecute() {
          DialectManager.INSTANCE.refresh(d, new NullProgressMonitor());
          if (gmf != null) {
            CanonicalSynchronizer cs = CanonicalSynchronizerFactory.INSTANCE.createCanonicalSynchronizer(gmf);
            // Layout belongs to ELK: never queue created views in Sirius' in-memory SiriusLayoutDataManager (it would
            // arrange them on the next offscreen export and keep the views reachable meanwhile).
            cs.storeViewsToArrange(SIRIUS_ARRANGE);
            cs.synchronize();
          }
        }
      });
      refreshedAt.put(d.getUid(), changes);
    }
  }

  private DiagramOps() {
  }

  static void installCallBack() {
    SiriusPlugin.getDefault().setUiCallback(CALLBACK);
  }

  // ---------------------------------------------------------------- lookup

  static DDiagram diagram(Session s, String repUid) {
    Object rep = ModelService.descriptor(s, repUid).getRepresentation();
    if (!(rep instanceof DDiagram)) {
      throw new IllegalArgumentException("not a diagram: " + repUid);
    }
    return (DDiagram) rep;
  }

  static DDiagramElement element(DDiagram d, String uid) {
    for (DDiagramElement e : d.getDiagramElements()) {
      if (uid.equals(e.getUid())) {
        return e;
      }
    }
    throw new IllegalArgumentException("no diagram element " + uid);
  }

  static Collection<AbstractToolDescription> allTools(Session s, DDiagram d) {
    return new DiagramComponentizationManager().getAllTools(s.getSelectedViewpoints(false), d.getDescription());
  }

  static AbstractToolDescription tool(Session s, DDiagram d, String name) {
    for (AbstractToolDescription t : allTools(s, d)) {
      if (name.equals(t.getName()) || name.equals(t.getLabel())) {
        return t;
      }
    }
    throw new IllegalArgumentException("no tool named " + name);
  }

  static IDiagramCommandFactory factory(Session s) {
    IDiagramCommandFactory f = DiagramCommandFactoryService.getInstance().getNewProvider()
        .getCommandFactory(s.getTransactionalEditingDomain());
    f.setUserInterfaceCallBack(CALLBACK);
    return f;
  }

  // ---------------------------------------------------------------- inspection

  static String semanticName(EObject o) {
    if (o == null) {
      return null;
    }
    EStructuralFeature f = o.eClass().getEStructuralFeature("name");
    Object v = f == null ? null : o.eGet(f);
    return v == null ? null : v.toString();
  }

  static Map<String, Object> describe(DDiagramElement e) {
    Map<String, Object> m = new LinkedHashMap<>();
    m.put("uid", e.getUid());
    m.put("kind", e.eClass().getName());
    DiagramElementMapping mapping = e.getDiagramElementMapping();
    m.put("mapping", mapping == null ? null : mapping.getName());
    m.put("name", e.getName());
    m.put("visible", e.isVisible());
    EObject target = e.getTarget();
    m.put("targetId", target == null ? null : EcoreUtil.getID(target));
    m.put("targetType", target == null ? null : target.eClass().getName());
    EObject parent = e.eContainer();
    m.put("parent", parent instanceof DDiagramElement ? ((DDiagramElement) parent).getUid() : null);
    if (e instanceof DEdge) {
      DEdge edge = (DEdge) e;
      m.put("source", edge.getSourceNode() instanceof DDiagramElement ? ((DDiagramElement) edge.getSourceNode()).getUid() : null);
      m.put("target", edge.getTargetNode() instanceof DDiagramElement ? ((DDiagramElement) edge.getTargetNode()).getUid() : null);
    }
    View v = SiriusGMFHelper.getGmfView(e);
    m.put("gmf", v == null ? null : gmf(v));
    return m;
  }

  static Map<String, Object> gmf(View v) {
    Map<String, Object> m = new LinkedHashMap<>();
    m.put("type", v.getType());
    if (v instanceof Node) {
      LayoutConstraint lc = ((Node) v).getLayoutConstraint();
      if (lc instanceof Bounds) {
        Bounds b = (Bounds) lc;
        m.put("x", b.getX());
        m.put("y", b.getY());
        m.put("w", b.getWidth());
        m.put("h", b.getHeight());
      }
    } else if (v instanceof Edge) {
      Edge e = (Edge) v;
      if (e.getBendpoints() instanceof RelativeBendpoints) {
        m.put("bendpoints", ((RelativeBendpoints) e.getBendpoints()).getPoints().size());
      }
      m.put("sourceAnchor", e.getSourceAnchor() instanceof IdentityAnchor ? ((IdentityAnchor) e.getSourceAnchor()).getId() : null);
      m.put("targetAnchor", e.getTargetAnchor() instanceof IdentityAnchor ? ((IdentityAnchor) e.getTargetAnchor()).getId() : null);
    }
    return m;
  }

  static Object elements(String aird, String rep) {
    Session s = ModelService.session(aird);
    DDiagram d = diagram(s, rep);
    ensureFresh(s, d);
    List<Object> out = new ArrayList<>();
    for (DDiagramElement e : d.getDiagramElements()) {
      out.add(describe(e));
    }
    return out;
  }

  static Object tools(String aird, String rep) {
    Session s = ModelService.session(aird);
    DDiagram d = diagram(s, rep);
    List<Object> out = new ArrayList<>();
    for (AbstractToolDescription t : allTools(s, d)) {
      Map<String, Object> m = new LinkedHashMap<>();
      m.put("name", t.getName());
      m.put("label", t.getLabel());
      m.put("type", t.eClass().getName());
      List<String> mappings = new ArrayList<>();
      if (t instanceof NodeCreationDescription) {
        ((NodeCreationDescription) t).getNodeMappings().forEach(x -> mappings.add(x.getName()));
      } else if (t instanceof ContainerCreationDescription) {
        ((ContainerCreationDescription) t).getContainerMappings().forEach(x -> mappings.add(x.getName()));
      } else if (t instanceof EdgeCreationDescription) {
        ((EdgeCreationDescription) t).getEdgeMappings().forEach(x -> mappings.add(x.getName()));
      }
      m.put("mappings", mappings);
      out.add(m);
    }
    return out;
  }

  // ---------------------------------------------------------------- mutation

  /**
   * Run a palette tool. Parameters: container (element uid, absent = diagram) for node/container tools; source+target
   * for edge tools; element (+ name) for direct edit / generic tools.
   */
  static Object applyTool(String aird, String rep, String toolName, Map<String, String> p) {
    Session s = ModelService.session(aird);
    DDiagram d = diagram(s, rep);
    AbstractToolDescription t = tool(s, d, toolName);
    Command cmd = SequenceOps.build(s, d, t, p); // ordered tools on scenarios (messages, fragments, operands)
    boolean ordered = cmd != SequenceOps.NOT_HANDLED;
    if (!ordered) {
      cmd = buildCommand(factory(s), d, t, p);
    }
    Map<String, Object> r = execute(s, d, "tool " + toolName, cmd, p);
    if (ordered) {
      r.put("sequence", true); // vertical position is event order: no placing, no edge routing afterwards
      return r;
    }
    PaletteOps.place(aird, rep, r, p); // palette drop point: put the created node where the user clicked
    return r;
  }

  /** The Sirius command a palette tool would run, for the given target parameters (see {@link #applyTool}). */
  static Command buildCommand(IDiagramCommandFactory f, DDiagram d, AbstractToolDescription t, Map<String, String> p) {
    if (t instanceof NodeCreationDescription) {
      NodeCreationDescription nt = (NodeCreationDescription) t;
      String c = p.get("container");
      // the editor's own guards first (CreationUtil): is the tool's mapping allowed in this container at all
      NodeCreationDescriptionQuery nq = new NodeCreationDescriptionQuery(nt);
      if (c == null) {
        return nq.canCreateIn(d) ? f.buildCreateNodeCommandFromTool(d, nt) : null;
      }
      DDiagramElement ce = element(d, c);
      if (ce instanceof DNode) {
        return nq.canCreateIn((DNode) ce) ? f.buildCreateNodeCommandFromTool((DNode) ce, nt) : null;
      }
      return ce instanceof DDiagramElementContainer && nq.canCreateIn((DDiagramElementContainer) ce)
          ? f.buildCreateNodeCommandFromTool((DDiagramElementContainer) ce, nt) : null;
    }
    if (t instanceof ContainerCreationDescription) {
      ContainerCreationDescription ct = (ContainerCreationDescription) t;
      String c = p.get("container");
      ContainerCreationDescriptionQuery cq = new ContainerCreationDescriptionQuery(ct);
      if (c == null) {
        return cq.canCreateIn(d) ? f.buildCreateContainerCommandFromTool(d, ct) : null;
      }
      DDiagramElement ce = element(d, c);
      return ce instanceof DDiagramElementContainer && cq.canCreateIn((DDiagramElementContainer) ce)
          ? f.buildCreateContainerCommandFromTool((DDiagramElementContainer) ce, ct) : null;
    }
    if (t instanceof EdgeCreationDescription) {
      DDiagramElement src = element(d, req(p, "source"));
      DDiagramElement tgt = element(d, req(p, "target"));
      if (!(src instanceof EdgeTarget) || !(tgt instanceof EdgeTarget)
          || !new EdgeCreationDescriptionQuery((EdgeCreationDescription) t).canBeAppliedOn(src, tgt)) {
        return null;
      }
      return f.buildCreateEdgeCommandFromTool((EdgeTarget) src, (EdgeTarget) tgt, (EdgeCreationDescription) t);
    }
    if (t instanceof DirectEditLabel) {
      return f.buildDirectEditLabelFromTool(element(d, req(p, "element")), (DirectEditLabel) t, req(p, "name"));
    }
    if (t instanceof ToolDescription) {
      String el = p.get("element") != null ? p.get("element") : p.get("container");
      return f.buildGenericToolCommandFromTool(el == null ? d : element(d, el), (ToolDescription) t);
    }
    if (t instanceof DeleteElementDescription) {
      return f.buildDeleteDiagramElement(element(d, req(p, "element")));
    }
    throw new IllegalArgumentException("tool type not supported yet: " + t.eClass().getName());
  }

  /**
   * Delete. {@code via=sirius}: Sirius delete tools (Capella's odesigns disable these with a "No delete" tool whose
   * precondition is false, so it is a no-op for model deletion). Default {@code via=capella}: Capella's own
   * CapellaDeleteCommand on the semantic target, as the editor's delete key does. {@code dialogs=raw} lets Capella open
   * its real confirmation dialog (the watchdog must deal with it); default routes the confirmation into the puppet's
   * interaction protocol (answer = confirm param).
   */
  static Object delete(String aird, String rep, String elementUid, boolean fromModel, Map<String, String> p) {
    Session s = ModelService.session(aird);
    DDiagram d = diagram(s, rep);
    DDiagramElement e = element(d, elementUid);
    if (!fromModel || "sirius".equals(p.get("via"))) {
      IDiagramCommandFactory f = factory(s);
      Command cmd = fromModel ? f.buildDeleteDiagramElement(e) : f.buildDeleteFromDiagramCommand(e);
      return execute(s, d, fromModel ? "sirius delete from model" : "delete from diagram", cmd, p);
    }
    List<EObject> selection = List.of(e.getTarget());
    // history names what the user sees: in mono-part diagrams the box is a Part, but it stands for its component
    EObject shown = e.getTarget();
    EStructuralFeature typeF = shown == null ? null : shown.eClass().getEStructuralFeature("abstractType");
    if (typeF != null && shown.eGet(typeF) instanceof EObject) {
      shown = (EObject) shown.eGet(typeF);
    }
    String shownId = shown == null ? null : EcoreUtil.getID(shown);
    ExecutionManager em = TransactionHelper.getExecutionManager(selection);
    boolean raw = "raw".equals(p.get("dialogs"));
    Command cmd = raw ? new CapellaDeleteCommand(em, selection, true, true, true)
        : new CapellaDeleteCommand(em, selection, true, true, true) {
          @Override
          protected boolean isConfirmationRequired() {
            return true;
          }

          @Override
          protected boolean confirmDeletion() {
            Ui.event(Json.obj("type", "capella-confirm", "question", "ConfirmDeleteCapellaElementDialog", "detail",
                getAllElementsToDelete().size() + " elements to delete", "answer", HeadlessCallBack.confirm));
            return HeadlessCallBack.confirm;
          }
        };
    // CapellaDeleteCommand manages its own transaction (ensureTransaction=true): run it directly, not on the stack.
    Map<String, Object> r = execute(s, d, raw ? "capella delete (raw dialogs)" : "capella delete", cmd, p, true);
    ChangeFeed.annotateTarget(shownId); // after: only a request that changed something has an entry to annotate
    return r;
  }

  static Map<String, Object> execute(Session s, DDiagram d, String what, Command cmd, Map<String, String> p) {
    return execute(s, d, what, cmd, p, false);
  }

  private static Map<String, Object> execute(Session s, DDiagram d, String what, Command cmd, Map<String, String> p,
      boolean selfTransacted) {
    ensureFresh(s, d);
    HeadlessCallBack.reset();
    HeadlessCallBack.name = p.get("name");
    if (p.get("pick") != null) {
      HeadlessCallBack.pickIds = List.of(p.get("pick").split(","));
    }
    HeadlessCallBack.confirm = !"false".equals(p.get("confirm"));
    if (p.get("show") != null) {
      HeadlessCallBack.show = List.of(p.get("show").split(","));
    }
    if (p.get("hide") != null) {
      HeadlessCallBack.hide = List.of(p.get("hide").split(","));
    }
    Map<String, DDiagramElement> before = snapshot(d);
    int semanticBefore = semanticCount(s);
    long t = System.nanoTime();
    boolean executable = cmd != null && cmd.canExecute();
    boolean noop = false;
    if (executable) {
      if (selfTransacted) {
        cmd.execute();
      } else {
        CommandStack cs = s.getTransactionalEditingDomain().getCommandStack();
        cs.execute(cmd);
        // a tool whose dialog was cancelled changes nothing but still lands on the stack; take it off again, or a
        // later stack undo would pop this empty command instead of the user's operation
        if (!ChangeFeed.hasPending() && cs.canUndo() && cs.getUndoCommand() != null
            && java.util.Objects.equals(cs.getUndoCommand().getLabel(), cmd.getLabel())) {
          cs.undo();
          noop = true;
        }
      }
    }
    long ms = (System.nanoTime() - t) / 1_000_000;
    if (executable) {
      changes++;
      if (!"false".equals(p.get("refresh"))) {
        ensureFresh(s, d);
      }
      sequenceLayout(s, d);
    }
    Map<String, DDiagramElement> after = snapshot(d);
    List<Object> added = new ArrayList<>();
    List<Object> removed = new ArrayList<>();
    after.forEach((k, v) -> {
      if (!before.containsKey(k)) {
        added.add(describe(v));
      }
    });
    before.forEach((k, v) -> {
      if (!after.containsKey(k)) {
        removed.add(k);
      }
    });
    HeadlessCallBack.reset();
    CommandStack st = s.getTransactionalEditingDomain().getCommandStack();
    return Json.obj("op", what, "commandLabel", cmd == null ? null : cmd.getLabel(), "undoLabel", st.canUndo() ? undoLabel(st) : null, "executed", executable && !noop, "noop", noop, "ms", ms, "added", added, "removed", removed,
        "semanticDelta", semanticCount(s) - semanticBefore, "dirty", s.getStatus().toString(),
        "interactions", Ui.drainEvents());
  }

  private static Map<String, DDiagramElement> snapshot(DDiagram d) {
    Map<String, DDiagramElement> m = new HashMap<>();
    for (DDiagramElement e : d.getDiagramElements()) {
      m.put(e.getUid(), e);
    }
    return m;
  }

  /** Total number of semantic model objects (cheap proxy for "the model changed"). */
  private static int semanticCount(Session s) {
    int[] n = new int[1];
    s.getSemanticResources().forEach(r -> r.getAllContents().forEachRemaining(o -> n[0]++));
    return n[0];
  }

  /** Create/remove GMF views for the Sirius diagram (what an open editor would do). */
  /**
   * Sequence diagrams: vertical position is event order, kept consistent by Sirius' sequence layout. The desktop
   * editor runs it after every change (a trigger its edit part installs); headless, nobody would, so we run the same
   * business-level command ourselves after each change, as housekeeping of that operation.
   */
  static void sequenceLayout(Session s, DDiagram d) {
    if (!(d instanceof org.eclipse.sirius.diagram.sequence.SequenceDDiagram)) {
      return;
    }
    org.eclipse.gmf.runtime.notation.Diagram gmf = SiriusGMFHelper.getGmfDiagram(d);
    if (gmf == null) {
      return;
    }
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    domain.getCommandStack().execute(new RecordingCommand(domain, "puppet: sequence layout") {
      @Override
      protected void doExecute() {
        // internal Sirius class (business layer, no UI): tracked touchpoint
        new org.eclipse.sirius.diagram.sequence.business.internal.refresh.RefreshLayoutCommand(domain, gmf, true).execute();
      }
    });
  }

  static Object sync(String aird, String rep) {
    Session s = ModelService.session(aird);
    DDiagram d = diagram(s, rep);
    long t = System.nanoTime();
    int[] counts = sync(s, d);
    return Json.obj("ms", (System.nanoTime() - t) / 1_000_000, "missingBefore", counts[0], "missingAfter", counts[1]);
  }

  static int[] sync(Session s, DDiagram d) {
    int missingBefore = missingViews(d);
    Diagram gmf = SiriusGMFHelper.getGmfDiagram(d);
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    domain.getCommandStack().execute(new RecordingCommand(domain, "puppet: canonical sync") {
      @Override
      protected void doExecute() {
        CanonicalSynchronizer cs = CanonicalSynchronizerFactory.INSTANCE.createCanonicalSynchronizer(gmf);
        cs.storeViewsToArrange(SIRIUS_ARRANGE);
        cs.synchronize();
      }
    });
    return new int[] { missingBefore, missingViews(d) };
  }

  /** Sirius diagram refresh (re-evaluates mappings against the semantic model), as "F5" in the editor. */
  static void refresh(Session s, DDiagram d) {
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    domain.getCommandStack().execute(new RecordingCommand(domain, "puppet: refresh") {
      @Override
      protected void doExecute() {
        DialectManager.INSTANCE.refresh(d, new NullProgressMonitor());
      }
    });
  }

  static Object refresh(String aird, String rep) {
    Session s = ModelService.session(aird);
    DDiagram d = diagram(s, rep);
    int before = d.getDiagramElements().size();
    long t = System.nanoTime();
    refresh(s, d);
    return Json.obj("ms", (System.nanoTime() - t) / 1_000_000, "elementsBefore", before, "elementsAfter",
        d.getDiagramElements().size());
  }

  static int missingViews(DDiagram d) {
    int n = 0;
    for (DDiagramElement e : d.getDiagramElements()) {
      if (SiriusGMFHelper.getGmfView(e) == null) {
        n++;
      }
    }
    return n;
  }

  /**
   * Commands nobody asked for: our own "puppet: …" ones, and Sirius' sequence "Refresh graphical layout", which the
   * sequence edit part runs on activation, i.e. every time a sequence diagram is rendered offscreen.
   */
  static boolean isHousekeeping(String label) {
    return label != null && (label.startsWith("puppet:") || SEQUENCE_REFRESH_LABEL.equals(label));
  }

  private static final String SEQUENCE_REFRESH_LABEL = org.eclipse.sirius.diagram.sequence.Messages.RefreshLayoutCommand_commandName;

  /**
   * The label of what the next undo undoes. Items run through the real diagram editor (context menus) are GMF operations
   * in the shared history: EMF's getUndoCommand() is null for them although canUndo() is true.
   */
  static String undoLabel(CommandStack st) {
    if (st.getUndoCommand() != null) {
      return st.getUndoCommand().getLabel();
    }
    if (st instanceof IWorkspaceCommandStack) {
      IWorkspaceCommandStack ws = (IWorkspaceCommandStack) st;
      IUndoableOperation op = ws.getOperationHistory().getUndoOperation(ws.getDefaultUndoContext());
      return op == null ? null : op.getLabel();
    }
    return null;
  }

  /** Undo one user operation, together with the "puppet: …" housekeeping commands (refresh/sync) stacked on it. */
  static Object undo(String aird) {
    Session s = ModelService.session(aird);
    CommandStack st = s.getTransactionalEditingDomain().getCommandStack();
    List<String> housekeeping = new ArrayList<>();
    while (st.canUndo() && isHousekeeping(undoLabel(st))) {
      housekeeping.add(undoLabel(st));
      st.undo();
    }
    boolean can = st.canUndo();
    String label = can ? undoLabel(st) : null;
    if (can) {
      st.undo();
      changes++;
    }
    return Json.obj("undone", can, "label", label, "housekeeping", housekeeping, "interactions", Ui.drainEvents());
  }

  /** Debug view of the EMF command stack (BasicCommandStack internals via reflection). */
  static Object stack(String aird) throws Exception {
    CommandStack st = ModelService.session(aird).getTransactionalEditingDomain().getCommandStack();
    if (st instanceof IWorkspaceCommandStack) {
      IWorkspaceCommandStack ws = (IWorkspaceCommandStack) st;
      IUndoContext ctx = ws.getDefaultUndoContext();
      List<Object> out = new ArrayList<>();
      for (IUndoableOperation op : ws.getOperationHistory().getUndoHistory(ctx)) {
        out.add(Json.obj("label", op.getLabel(), "canUndo", op.canUndo()));
      }
      IOperationHistory h = ws.getOperationHistory();
      Map<String, Integer> byContext = new LinkedHashMap<>();
      for (IUndoableOperation op : h.getUndoHistory(IOperationHistory.GLOBAL_UNDO_CONTEXT)) {
        for (IUndoContext c : op.getContexts()) {
          byContext.merge(c.getLabel() + " (" + c.getClass().getSimpleName() + ")", 1, Integer::sum);
        }
      }
      return Json.obj("stackClass", st.getClass().getName(), "limit", h.getLimit(ctx), "undoHistory", out,
          "globalUndoHistorySize", h.getUndoHistory(IOperationHistory.GLOBAL_UNDO_CONTEXT).length,
          "globalByContext", byContext);
    }
    Class<?> c = st.getClass();
    while (c != null && !c.getName().equals("org.eclipse.emf.common.command.BasicCommandStack")) {
      c = c.getSuperclass();
    }
    java.lang.reflect.Field list = c.getDeclaredField("commandList");
    java.lang.reflect.Field top = c.getDeclaredField("top");
    list.setAccessible(true);
    top.setAccessible(true);
    List<Object> out = new ArrayList<>();
    for (Object o : (List<?>) list.get(st)) {
      Command cmd = (Command) o;
      out.add(Json.obj("label", cmd.getLabel(), "class", cmd.getClass().getName(), "canUndo", cmd.canUndo()));
    }
    return Json.obj("stackClass", st.getClass().getName(), "top", top.get(st), "commands", out);
  }

  /** Drop the undo history of a session (e.g. after save): it legitimately retains every executed command. */
  static Object flushUndo(String aird) {
    Session s = ModelService.session(aird);
    CommandStack st = s.getTransactionalEditingDomain().getCommandStack();
    st.flush();
    int global = 0;
    if (st instanceof IWorkspaceCommandStack) {
      IOperationHistory h = ((IWorkspaceCommandStack) st).getOperationHistory();
      global = h.getUndoHistory(IOperationHistory.GLOBAL_UNDO_CONTEXT).length;
      h.dispose(IOperationHistory.GLOBAL_UNDO_CONTEXT, true, true, true);
    }
    return Json.obj("flushed", true, "globalOperationsDisposed", global);
  }

  /**
   * Image export builds an offscreen GMF edit part whose DiagramCommandStack records operations in the global
   * operation history under its own undo context. Nobody disposes them, and they pin model/notation objects (including
   * deleted ones) forever. Render operations are never user-undoable: drop them after each export.
   */
  static int disposeRenderOperations(Session s) {
    CommandStack st = s.getTransactionalEditingDomain().getCommandStack();
    if (!(st instanceof IWorkspaceCommandStack)) {
      return 0;
    }
    IOperationHistory h = ((IWorkspaceCommandStack) st).getOperationHistory();
    java.util.Set<IUndoContext> renderContexts = new java.util.HashSet<>();
    for (IUndoableOperation op : h.getUndoHistory(IOperationHistory.GLOBAL_UNDO_CONTEXT)) {
      for (IUndoContext c : op.getContexts()) {
        if (c instanceof ObjectUndoContext
            && ((ObjectUndoContext) c).getObject() instanceof org.eclipse.gef.commands.CommandStack) {
          renderContexts.add(c);
        }
      }
    }
    for (IUndoContext c : renderContexts) {
      h.dispose(c, true, true, true);
    }
    return renderContexts.size();
  }

  /** The operation history keeps 20 operations per context unless an editor raises it: make it explicit. */
  static void configureUndo(Session s) {
    CommandStack st = s.getTransactionalEditingDomain().getCommandStack();
    if (st instanceof IWorkspaceCommandStack) {
      IWorkspaceCommandStack ws = (IWorkspaceCommandStack) st;
      ws.getOperationHistory().setLimit(ws.getDefaultUndoContext(), Integer.getInteger("puppet.undoLimit", 500));
    }
  }

  static Object save(String aird) {
    Session s = ModelService.session(aird);
    long t = System.nanoTime();
    ChangeFeed.flush();
    long contains = ChangeFeed.currentSeq(); // UI thread: no other operation can run between this and the save
    s.save(new NullProgressMonitor());
    return Json.obj("saved", aird, "seq", contains, "ms", (System.nanoTime() - t) / 1_000_000, "interactions",
        Ui.drainEvents());
  }

  static String req(Map<String, String> p, String k) {
    String v = p.get(k);
    if (v == null || v.isEmpty()) {
      throw new IllegalArgumentException("missing parameter: " + k);
    }
    return v;
  }
}
