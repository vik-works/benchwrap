// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.core.resources.IFile;
import org.eclipse.core.resources.IProject;
import org.eclipse.draw2d.geometry.Point;
import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.gef.EditPart;
import org.eclipse.gef.commands.Command;
import org.eclipse.gmf.runtime.common.core.command.ICommand;
import org.eclipse.gmf.runtime.diagram.ui.editparts.DiagramEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IGraphicalEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ShapeCompartmentEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ShapeEditPart;
import org.eclipse.gmf.runtime.diagram.ui.requests.CreateConnectionViewAndElementRequest;
import org.eclipse.gmf.runtime.diagram.ui.requests.DropObjectsRequest;
import org.eclipse.gmf.runtime.emf.type.core.ElementTypeRegistry;
import org.eclipse.gmf.runtime.emf.type.core.IElementType;
import org.eclipse.gmf.runtime.emf.type.core.requests.CreateElementRequest;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.commands.wrappers.GEFtoEMFCommandWrapper;
import org.eclipse.papyrus.infra.architecture.ArchitectureDescriptionUtils;
import org.eclipse.papyrus.infra.architecture.ArchitectureDomainManager;
import org.eclipse.papyrus.infra.architecture.representation.PapyrusRepresentationKind;
import org.eclipse.papyrus.infra.core.architecture.RepresentationKind;
import org.eclipse.papyrus.infra.core.resource.ModelSet;
import org.eclipse.papyrus.infra.core.services.ExtensionServicesRegistry;
import org.eclipse.papyrus.infra.core.services.ServiceException;
import org.eclipse.papyrus.infra.core.services.ServicesRegistry;
import org.eclipse.papyrus.infra.emf.commands.CreateModelInModelSetCommand;
import org.eclipse.papyrus.infra.emf.gmf.command.GMFtoEMFCommandWrapper;
import org.eclipse.papyrus.infra.services.edit.service.ElementEditServiceUtils;
import org.eclipse.papyrus.infra.services.edit.service.IElementEditService;
import org.eclipse.papyrus.infra.viewpoints.policy.ViewPrototype;
import org.eclipse.uml2.uml.AggregationKind;
import org.eclipse.uml2.uml.Class;
import org.eclipse.uml2.uml.NamedElement;
import org.eclipse.uml2.uml.Property;
import org.eclipse.uml2.uml.UMLPackage;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/**
 * Creating things the way the Papyrus UI does: semantic elements through Papyrus element types and the edit service,
 * diagrams through the architecture framework's {@link ViewPrototype}, views through GEF requests (drop, create
 * connection) on an offscreen edit-part tree, every change a command on the model's editing domain.
 */
final class EditOps {

  static final String SYSML16_CONTEXT = "org.eclipse.papyrus.sysml.architecture.SysML16";
  static final String SYSML16_VIEWPOINT = "org.eclipse.papyrus.sysml16.standard.modeling";
  static final String BDD = "org.eclipse.papyrus.sysml16.diagram.blockdefinition";
  static final String IBD = "org.eclipse.papyrus.sysml16.diagram.internalblock";
  static final String BLOCK = "org.eclipse.papyrus.SysML16.Block";
  static final String COMPOSITION_EDGE = "org.eclipse.papyrus.umldi.AssociationCompositeDirected_Edge";

  private EditOps() {
  }

  // ---------------------------------------------------------------- semantic

  static EObject create(ModelService.Session s, EObject container, String typeId, String name) {
    try {
      return CreateOps.create(s, container, typeId, name, null);
    } catch (RuntimeException e) {
      throw e;
    } catch (Exception e) {
      throw new IllegalStateException(e);
    }
  }

  // ---------------------------------------------------------------- diagrams

  static Diagram createDiagram(ModelService.Session s, EObject owner, String kindId, String name) {
    RepresentationKind kind = ArchitectureDomainManager.getInstance().getRepresentationKindById(kindId);
    if (!(kind instanceof PapyrusRepresentationKind)) {
      throw new IllegalArgumentException("not a Papyrus representation kind: " + kindId);
    }
    if (name == null || name.isBlank()) {
      // without a name Papyrus asks for one in a dialog, which the puppet's dialog guard cancels: nothing is created
      name = defaultName(owner, kind);
    }
    Set<Diagram> before = new HashSet<>(ModelService.diagramsOf(s));
    ViewPrototype proto = ViewPrototype.get((PapyrusRepresentationKind) kind);
    // Papyrus 7.1 reads the command result before executing the command (AbstractPapyrusGmfCreateDiagramCommandHandler
    // .createDiagram), so the boolean is false even on success: look for the new diagram instead.
    boolean ok = proto.instantiateOn(owner, name, false);
    for (Diagram d : ModelService.diagramsOf(s)) {
      if (!before.contains(d)) {
        return d;
      }
    }
    throw new IllegalStateException("could not create " + kindId + " on " + ModelService.id(owner) + " (instantiateOn="
        + ok + ", architecture context " + new ArchitectureDescriptionUtils(s.modelSet).getArchitectureContextId() + ")");
  }

  /** "Vehicle Internal Block Diagram": the owner's name and the kind's label without its language prefix. */
  static String defaultName(EObject owner, RepresentationKind kind) {
    String label = kind.getName() == null ? "Diagram" : kind.getName().replaceFirst("^SysML \\S+ ", "");
    String who = owner instanceof NamedElement ne && ne.getName() != null && !ne.getName().isBlank() ? ne.getName() : "";
    return who.isEmpty() ? label : who + " " + label;
  }

  /** /createDiagram?id&kind[&name] → Capella's {uid, name, kind, ms, elements} (+ the /diagrams item). */
  static Object createDiagramRoute(String di, String owner, String kind, String name) {
    ModelService.Session s = ModelService.session(di);
    long t = System.nanoTime();
    Diagram d = createDiagram(s, ModelService.find(s, owner), KindOps.resolve(kind), name);
    RenderOps.withEditParts(s, d, (dep, gen) -> null); // the new diagram's "editor" (its first-time notation writes)
    Map<String, Object> m = ModelService.describe(s, d);
    return Json.obj("uid", m.get("uid"), "name", d.getName(), "kind", m.get("kind"), "ms",
        (System.nanoTime() - t) / 1_000_000, "elements", DiagramOps.primaryViews(d).size(), "diagram", m,
        "interactions", Ui.drainEvents());
  }

  // ---------------------------------------------------------------- views

  /** What a drag from the model explorer does: drop semantic elements on the diagram (or into a container view). */
  static List<View> drop(ModelService.Session s, Diagram d, String intoView, List<EObject> elements, int x, int y) {
    return RenderOps.withEditParts(s, d, (dep, gen) -> {
      EditPart target = dep;
      List<EditPart> candidates = List.of(dep);
      if (intoView != null) {
        // into a shape: its list compartments (attributes, operations, literals, proxy ports), its shape compartments
        // (structure), then the shape itself (a port goes onto its block's shape, a border item); the first that takes it
        candidates = dropCandidates(editPart(dep, (View) ModelService.find(s, intoView)));
        target = candidates.get(0);
      }
      Set<View> before = new HashSet<>(allViews(d));
      List<View> created = new ArrayList<>();
      int i = 0;
      for (EObject e : elements) {
        DropObjectsRequest req = new DropObjectsRequest();
        req.setObjects(List.of(e));
        req.setLocation(new Point(x + 220 * i++, y));
        Command c = null;
        for (EditPart alt : candidates) {
          Command c2 = alt.getCommand(req);
          if (c2 != null && c2.canExecute()) {
            c = c2;
            target = alt;
            break;
          }
        }
        if (c == null || !c.canExecute()) {
          throw new IllegalArgumentException("drop of " + ModelService.id(e) + " not possible on " + ModelService.id(
              target.getModel() instanceof EObject ? (EObject) target.getModel() : d));
        }
        s.stack().execute(GEFtoEMFCommandWrapper.wrap(c));
        dep.getViewer().flush();
      }
      for (View v : allViews(d)) {
        // the shape itself, not its labels and compartments (which reference the same element)
        boolean sub = v.eContainer() instanceof View && ((View) v.eContainer()).getElement() == v.getElement();
        if (!before.contains(v) && !sub && v.getElement() != null && elements.contains(v.getElement())) {
          created.add(v);
        }
      }
      return created;
    });
  }

  /**
   * /drop in the Capella shape: {@code id} = model element(s) (comma-separated), {@code target} = view uid to drop
   * into ("" or absent = the diagram background), {@code x, y} absolute. Returns a ToolResult (added/removed views).
   */
  static Object dropRoute(String di, String uid, String target, String elements, int x, int y) {
    return dropRoute(di, uid, target, elements, x, y, null);
  }

  /** As above; {@code classes} (comma list, may be null) = Papyrus' "CSS class" style on every new shape or edge. */
  static Object dropRoute(String di, String uid, String target, String elements, int x, int y, String classes) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    List<EObject> es = new ArrayList<>();
    for (String id : elements.split(",")) {
      es.add(ModelService.find(s, id.trim()));
    }
    Map<String, View> before = DiagramOps.primaryViews(d);
    int semBefore = DiagramOps.semanticCount(s);
    long t = System.nanoTime();
    drop(s, d, target == null || target.isEmpty() ? null : target, es, x, y);
    List<Object> added = new ArrayList<>();
    DiagramOps.primaryViews(d).forEach((k, v) -> {
      if (!before.containsKey(k)) {
        added.add(DiagramOps.describe(v));
      }
    });
    List<String> addedUids = new ArrayList<>();
    for (Object a : added) {
      addedUids.add((String) ((Map<?, ?>) a).get("uid"));
    }
    if (classes != null && !classes.isBlank() && !addedUids.isEmpty()) {
      List<View> views = new ArrayList<>();
      for (String u : addedUids) {
        EObject v = d.eResource() == null ? null : d.eResource().getEObject(u);
        if (v instanceof View) {
          views.add((View) v);
        }
      }
      s.stack().execute(new org.eclipse.emf.transaction.RecordingCommand(s.domain, "CSS classes") {
        @Override
        protected void doExecute() {
          for (View v : views) {
            org.eclipse.gmf.runtime.notation.StringListValueStyle st =
                org.eclipse.gmf.runtime.notation.NotationFactory.eINSTANCE.createStringListValueStyle();
            st.setName("cssClass");
            for (String c : classes.split(",")) {
              if (!c.isBlank()) {
                st.getStringListValue().add(c.trim());
              }
            }
            v.getStyles().add(st);
          }
        }
      });
    }
    StackGroups.setInverse(() -> {
      org.eclipse.gmf.runtime.common.core.command.CompositeCommand cc =
          new org.eclipse.gmf.runtime.common.core.command.CompositeCommand("undo drop");
      for (String u : addedUids) {
        EObject v = d.eResource() == null ? null : d.eResource().getEObject(u);
        if (v instanceof View) {
          cc.add(new org.eclipse.gmf.runtime.diagram.core.commands.DeleteCommand(s.domain, (View) v));
          // and the stereotype comment shapes attached to it (Papyrus' hidden helpers)
          for (Object e : ((View) v).getSourceEdges()) {
            View tv = ((org.eclipse.gmf.runtime.notation.Edge) e).getTarget();
            if (tv != null && String.valueOf(tv.getType()).startsWith("StereotypeComment")) {
              cc.add(new org.eclipse.gmf.runtime.diagram.core.commands.DeleteCommand(s.domain, tv));
            }
          }
        }
      }
      return cc.isEmpty() ? null : org.eclipse.papyrus.infra.emf.gmf.command.GMFtoEMFCommandWrapper.wrap(cc);
    });
    if (!es.isEmpty()) {
      ChangeFeed.annotateTarget(ModelService.id(es.get(0)));
      ChangeFeed.annotate("summary", "Show " + es.size() + " element(s) on “" + d.getName() + "”");
    }
    return Json.obj("op", "drop", "commandLabel", "drop", "undoLabel", DiagramOps.undoLabel(s), "executed", true,
        "noop", added.isEmpty(), "ms", (System.nanoTime() - t) / 1_000_000, "added", added, "removed", List.of(),
        "semanticDelta", DiagramOps.semanticCount(s) - semBefore, "dirty", DiagramOps.dirty(s), "placed", true,
        "interactions", Ui.drainEvents());
  }

  /**
   * /dropTargets for a model element dragged from the tree ({@code id}): where a /drop of it would work, asked of the
   * edit parts the drop itself uses (a {@link DropObjectsRequest} per shape's compartment, and the background, whose
   * command is built and checked but never executed). "" = the diagram background, else the shapes' view uids.
   * A shape counts only when the drop shows the element in it: the shape is its owner's (or, for a part, the part's
   * type owns it). Papyrus also accepts drops that change the model instead (a Block dropped on a part re-types the
   * part and shows nothing), which a drag from the tree must not do unasked.
   */
  static Object dropTargetsRoute(String di, String uid, String id) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    EObject e = ModelService.find(s, id);
    long t = System.nanoTime();
    List<String> targets = RenderOps.withEditParts(s, d, (dep, gen) -> {
      List<String> out = new ArrayList<>();
      if (accepts(dep, e)) {
        out.add("");
      }
      DiagramOps.primaryViews(d).forEach((u, v) -> {
        Object ep = dep.getViewer().getEditPartRegistry().get(v);
        if (ep instanceof ShapeEditPart && shows(v, e)
            && dropCandidates((EditPart) ep).stream().anyMatch(c -> accepts(c, e))) {
          out.add(u);
        }
      });
      return out;
    });
    return Json.obj("id", id, "targets", targets, "ms", (System.nanoTime() - t) / 1_000_000);
  }

  /** Whether shape v stands for what owns e: its own element, or the type of the part it shows. */
  private static boolean shows(View v, EObject e) {
    EObject in = v.getElement();
    EObject owner = e.eContainer();
    return in != null && owner != null && (in == owner
        || in instanceof org.eclipse.uml2.uml.TypedElement && ((org.eclipse.uml2.uml.TypedElement) in).getType() == owner);
  }

  private static boolean accepts(EditPart target, EObject e) {
    DropObjectsRequest req = new DropObjectsRequest();
    req.setObjects(List.of(e));
    req.setLocation(new Point(40, 40));
    try {
      Command c = target.getCommand(req);
      return c != null && c.canExecute();
    } catch (RuntimeException ex) { // an edit policy that cannot answer for this element: not a target
      return false;
    }
  }

  /** What the palette's connection tool does: create the relationship and its edge between two shapes. */
  static void connect(ModelService.Session s, Diagram d, String typeId, EObject from, EObject to) {
    IElementType t = ElementTypeRegistry.getInstance().getType(typeId);
    if (t == null) {
      throw new IllegalArgumentException("unknown element type " + typeId);
    }
    RenderOps.withEditParts(s, d, (dep, gen) -> {
      EditPart src = shapeOf(dep, from);
      EditPart tgt = shapeOf(dep, to);
      // the connection tool's protocol: REQ_CONNECTION_START on the source, then REQ_CONNECTION_END on the target
      CreateConnectionViewAndElementRequest req = new CreateConnectionViewAndElementRequest(t,
          ((org.eclipse.gmf.runtime.emf.type.core.IHintedType) t).getSemanticHint(),
          ((IGraphicalEditPart) dep).getDiagramPreferencesHint());
      req.setType(org.eclipse.gef.RequestConstants.REQ_CONNECTION_START);
      req.setSourceEditPart(src);
      req.setTargetEditPart(src);
      Command start = src.getCommand(req);
      if (start == null) {
        throw new IllegalStateException(typeId + ": source " + ((View) src.getModel()).getType() + " ("
            + src.getClass().getSimpleName() + ") refuses REQ_CONNECTION_START");
      }
      // GMF's end step casts the start command to ICommandProxy; Papyrus' edit policies hand back a GEF compound
      // around it (one contribution per policy): use the proxy inside, as Papyrus' own connection tool ends up doing.
      if (start instanceof org.eclipse.gef.commands.CompoundCommand) {
        for (Object sc : ((org.eclipse.gef.commands.CompoundCommand) start).getCommands()) {
          if (sc instanceof org.eclipse.gmf.runtime.diagram.ui.commands.ICommandProxy) {
            start = (Command) sc;
            break;
          }
        }
      }
      req.setStartCommand(start);
      req.setTargetEditPart(tgt);
      req.setType(org.eclipse.gef.RequestConstants.REQ_CONNECTION_END);
      Command c = tgt.getCommand(req);
      if (c == null || !c.canExecute()) {
        throw new IllegalStateException(typeId + " not possible between " + ModelService.id(from) + " and "
            + ModelService.id(to) + " (end command " + c + ")");
      }
      s.stack().execute(GEFtoEMFCommandWrapper.wrap(c));
      return null;
    });
  }

  private static EditPart shapeOf(DiagramEditPart dep, EObject semantic) {
    for (Object o : dep.getViewer().getEditPartRegistry().entrySet()) {
      Map.Entry<?, ?> en = (Map.Entry<?, ?>) o;
      // not Papyrus' hidden "StereotypeComment" shape, which references the same element
      if (en.getValue() instanceof ShapeEditPart && en.getKey() instanceof View
          && ((View) en.getKey()).getElement() == semantic && ((View) en.getKey()).isVisible()
          && !String.valueOf(((View) en.getKey()).getType()).startsWith("StereotypeComment")) {
        return (EditPart) en.getValue();
      }
    }
    throw new IllegalArgumentException("not on the diagram: " + ModelService.id(semantic));
  }

  private static EditPart editPart(DiagramEditPart dep, View v) {
    Object ep = dep.getViewer().getEditPartRegistry().get(v);
    if (!(ep instanceof EditPart)) {
      throw new IllegalArgumentException("view has no edit part: " + ModelService.id(v));
    }
    return (EditPart) ep;
  }

  /** Where a drop on a shape may go: its list compartments, its shape compartments, then the shape itself. */
  private static List<EditPart> dropCandidates(EditPart ep) {
    List<EditPart> out = new ArrayList<>();
    for (Object c : ep.getChildren()) { // list compartments (attributes, operations, literals) first
      if (c instanceof org.eclipse.gmf.runtime.diagram.ui.editparts.CompartmentEditPart
          && !(c instanceof ShapeCompartmentEditPart)) {
        out.add((EditPart) c);
      }
    }
    for (Object c : ep.getChildren()) {
      if (c instanceof ShapeCompartmentEditPart) {
        out.add((EditPart) c);
      }
    }
    out.add(ep);
    return out;
  }

  private static List<View> allViews(Diagram d) {
    List<View> out = new ArrayList<>();
    d.eAllContents().forEachRemaining(o -> {
      if (o instanceof View) {
        out.add((View) o);
      }
    });
    return out;
  }

  // ---------------------------------------------------------------- the sample

  /**
   * A small SysML 1.6 model, built the way a user would build it in Papyrus: new SysML 1.6 model (architecture
   * context), three blocks, a BDD with the blocks and two composite associations, an IBD of the system block with its
   * parts. Kept open afterwards. If the model exists already, it is only opened.
   */
  static Object sample(String dir, String name, boolean federation) throws Exception {
    IProject p = ModelService.ensureProject(dir, name);
    IFile file = p.getFile(name + ".di");
    String di = file.getFullPath().toString();
    if (file.exists()) {
      Object open = ModelService.open(di, false);
      if (!federation) {
        return Json.obj("created", false, "open", open);
      }
      List<String> notes = new ArrayList<>();
      boolean changed = federate(ModelService.session(di), p, notes);
      return Json.obj("created", false, "federation", changed, "notes", notes, "open", open, "models",
          ModelService.models());
    }
    long t = System.nanoTime();
    ModelService.Session s = newModel(p, name);
    ModelSet ms = s.modelSet;
    EObject root = ModelService.root(s);

    Class vehicle = (Class) create(s, root, BLOCK, "Vehicle");
    Class engine = (Class) create(s, root, BLOCK, "Engine");
    Class wheel = (Class) create(s, root, BLOCK, "Wheel");

    Diagram bdd = createDiagram(s, root, BDD, "Vehicle Structure");
    drop(s, bdd, null, List.of(vehicle), 200, 40);
    drop(s, bdd, null, List.of(engine, wheel), 60, 300);
    List<String> notes = new ArrayList<>();
    for (Class part : List.of(engine, wheel)) {
      try {
        connect(s, bdd, COMPOSITION_EDGE, vehicle, part);
      } catch (RuntimeException e) {
        notes.add("composition " + part.getName() + ": " + e.getMessage());
      }
    }
    // The palette's composite association puts the part end where Papyrus' convention wants it; make sure the system
    // block owns composite parts typed by its components (what an IBD shows), whatever the convention.
    for (Class part : List.of(engine, wheel)) {
      boolean has = vehicle.getOwnedAttributes().stream()
          .anyMatch(a -> a.getType() == part && a.getAggregation() == AggregationKind.COMPOSITE_LITERAL);
      if (!has) {
        Property prop = (Property) create(s, vehicle, "org.eclipse.papyrus.uml.Property", part.getName().toLowerCase());
        setFeature(s, prop, UMLPackage.Literals.TYPED_ELEMENT__TYPE, part);
        setFeature(s, prop, UMLPackage.Literals.PROPERTY__AGGREGATION, AggregationKind.COMPOSITE_LITERAL);
        notes.add("part " + prop.getName() + " created directly (no composite end on " + vehicle.getName() + ")");
      }
    }

    Diagram ibd = createDiagram(s, vehicle, IBD, "Vehicle Parts");
    View frame = null;
    for (Object c : ibd.getChildren()) {
      if (c instanceof View && ((View) c).getElement() == vehicle) {
        frame = (View) c;
      }
    }
    if (frame == null) {
      drop(s, ibd, null, List.of(vehicle), 20, 20);
      for (Object c : ibd.getChildren()) {
        if (c instanceof View && ((View) c).getElement() == vehicle) {
          frame = (View) c;
        }
      }
    }
    List<EObject> parts = new ArrayList<>();
    for (Property a : vehicle.getOwnedAttributes()) {
      if (a.getAggregation() == AggregationKind.COMPOSITE_LITERAL) {
        parts.add(a);
      }
    }
    if (frame != null && !parts.isEmpty()) {
      drop(s, ibd, ModelService.id(frame), parts, 40, 60);
    }
    ModelService.write(ms);
    if (federation) {
      federate(s, p, notes);
    }
    return Json.obj("created", true, "di", di, "ms", (System.nanoTime() - t) / 1_000_000, "notes", notes,
        "diagrams", ModelService.diagrams(di), "models", ModelService.models());
  }

  /**
   * A new SysML 1.6 model {@code <name>.di/.uml/.notation} in the project, opened as a session (what Papyrus' "new
   * model" wizard does: ModelSet, CreateModelInModelSetCommand, the architecture context's new-model command).
   */
  static ModelService.Session newModel(IProject p, String name) throws Exception {
    String di = p.getFile(name + ".di").getFullPath().toString();
    URI uri = URI.createPlatformResourceURI(di, true);
    ServicesRegistry reg = new ExtensionServicesRegistry(org.eclipse.papyrus.infra.core.Activator.PLUGIN_ID);
    try {
      reg.startServicesByClassKeys(ModelSet.class);
    } catch (ServiceException ignored) {
      // as in Papyrus' CreateModelWizard: some services need the models first
    }
    ModelSet ms = reg.getService(ModelSet.class);
    ms.getTransactionalEditingDomain().getCommandStack().execute(new CreateModelInModelSetCommand(ms, uri));
    try {
      reg.startRegistry();
    } catch (ServiceException e) {
      PuppetApplication.log("registry started with errors (UI services in headless mode): " + e.getMessage());
    }
    ModelService.registerNoEditor(reg);
    ModelService.Session s = new ModelService.Session(di, reg, ms, null);
    ModelService.sessions.put(di, s);
    ChangeRecorder.attach(s);
    s.stack().execute(new ArchitectureDescriptionUtils(ms).createNewModel(SYSML16_CONTEXT,
        new String[] { SYSML16_VIEWPOINT }));
    ModelService.rename(s, ModelService.root(s), name);
    return s;
  }

  static final String PACKAGE = "org.eclipse.papyrus.uml.Package";
  static final String INTERFACE_BLOCK = "org.eclipse.papyrus.SysML16.InterfaceBlock";
  static final String FLEET = "Fleet";

  /**
   * The sample as a federation of files (idempotent, by name):
   * <ul>
   * <li>package {@code Interfaces} (an InterfaceBlock) in the main .uml, for other models to import;</li>
   * <li>package {@code Subsystems} (two blocks and a BDD) controlled into {@code Subsystems.uml/.notation/.di}, the
   * way Papyrus' "Control" menu does it (ControlModeManager, no dialog);</li>
   * <li>a second root model {@code Fleet} in the same project that imports {@code Interfaces} and has a block with a
   * part typed by the first model's {@code Vehicle} (a cross-file reference), shown on a BDD with the imported
   * block.</li>
   * </ul>
   * The SysML profile and the UML primitive types come with every SysML 1.6 model (profile application and package
   * import of the new-model command). Saves what it changes; returns whether it changed anything.
   */
  static boolean federate(ModelService.Session s, IProject p, List<String> notes) throws Exception {
    boolean changed = false;
    org.eclipse.uml2.uml.Model root = (org.eclipse.uml2.uml.Model) ModelService.root(s);
    org.eclipse.uml2.uml.Package interfaces = root.getNestedPackage("Interfaces");
    if (interfaces == null) {
      interfaces = (org.eclipse.uml2.uml.Package) create(s, root, PACKAGE, "Interfaces");
      create(s, interfaces, INTERFACE_BLOCK, "PowerInterface");
      changed = true;
    }
    org.eclipse.uml2.uml.Package subsystems = root.getNestedPackage("Subsystems");
    if (subsystems == null) {
      subsystems = (org.eclipse.uml2.uml.Package) create(s, root, PACKAGE, "Subsystems");
      Class battery = (Class) create(s, subsystems, BLOCK, "Battery");
      Class motor = (Class) create(s, subsystems, BLOCK, "Motor");
      Diagram bdd = createDiagram(s, subsystems, BDD, "Subsystems");
      drop(s, bdd, null, List.of(battery, motor), 60, 60);
      changed = true;
    }
    if (subsystems.eResource() == root.eResource()) {
      control(s, subsystems, subsystems.getName());
      changed = true;
    }
    if (changed) {
      ModelService.write(s.modelSet);
    }
    IFile fleetDi = p.getFile(FLEET + ".di");
    if (!fleetDi.exists()) {
      fleet(p, s, notes);
      changed = true;
    }
    return changed;
  }

  /**
   * Papyrus "Control" (split a package into its own .uml/.notation/.di): ControlModeManager's control command, the
   * one the menu runs, with the file next to the model ({@code <name>.uml}) and no dialog.
   */
  static void control(ModelService.Session s, EObject pkg, String fileName) {
    URI target = pkg.eResource().getURI().trimSegments(1).appendSegment(fileName).appendFileExtension("uml");
    org.eclipse.papyrus.infra.services.controlmode.ControlModeRequest req =
        new org.eclipse.papyrus.infra.services.controlmode.ControlModeRequest(s.domain, pkg, target);
    org.eclipse.papyrus.infra.services.controlmode.IControlModeManager mgr =
        org.eclipse.papyrus.infra.services.controlmode.ControlModeManager.getInstance();
    org.eclipse.emf.common.util.Diagnostic d = mgr.approveRequest(req);
    if (d != null && d.getSeverity() >= org.eclipse.emf.common.util.Diagnostic.ERROR) {
      throw new IllegalStateException("control of " + ModelService.name(pkg) + " refused: " + d.getMessage());
    }
    ICommand c = mgr.getControlCommand(req);
    if (c == null || !c.canExecute()) {
      throw new IllegalStateException("control of " + ModelService.name(pkg) + " not executable");
    }
    s.stack().execute(new GMFtoEMFCommandWrapper(c));
    if (pkg.eResource() == null || pkg.eResource().getURI().equals(pkg.eContainer().eResource().getURI())) {
      throw new IllegalStateException("control of " + ModelService.name(pkg) + " did not move it to " + target);
    }
  }

  /** The second root model: imports the first one's Interfaces, uses its Vehicle as a part type. */
  private static void fleet(IProject p, ModelService.Session demo, List<String> notes) throws Exception {
    ModelService.Session f = newModel(p, FLEET);
    EObject fleetRoot = ModelService.root(f);
    URI demoUml = ModelService.root(demo).eResource().getURI();
    org.eclipse.uml2.uml.Model other = (org.eclipse.uml2.uml.Model) f.modelSet.getResource(demoUml, true)
        .getContents().get(0);
    org.eclipse.uml2.uml.Package interfaces = other.getNestedPackage("Interfaces");
    Class vehicle = (Class) other.getOwnedType("Vehicle");
    f.stack().execute(new org.eclipse.emf.transaction.RecordingCommand(f.domain, "Import Interfaces") {
      @Override
      protected void doExecute() {
        ((org.eclipse.uml2.uml.Package) fleetRoot).createPackageImport(interfaces);
      }
    });
    Class fleetVehicle = (Class) create(f, fleetRoot, BLOCK, "FleetVehicle");
    Class depot = (Class) create(f, fleetRoot, BLOCK, "Depot");
    if (vehicle != null) {
      Property prop = (Property) create(f, fleetVehicle, "org.eclipse.papyrus.uml.Property", "vehicle");
      setFeature(f, prop, UMLPackage.Literals.TYPED_ELEMENT__TYPE, vehicle);
      setFeature(f, prop, UMLPackage.Literals.PROPERTY__AGGREGATION, AggregationKind.COMPOSITE_LITERAL);
    } else {
      notes.add("no Vehicle in " + demoUml + ": FleetVehicle has no part");
    }
    Diagram bdd = createDiagram(f, fleetRoot, BDD, "Fleet");
    drop(f, bdd, null, List.of(fleetVehicle, depot), 60, 60);
    if (vehicle != null) {
      try {
        drop(f, bdd, null, List.of(vehicle), 60, 300); // a view of an element of another file
      } catch (RuntimeException e) {
        notes.add("imported Vehicle not shown on the Fleet BDD: " + e.getMessage());
      }
    }
    ModelService.write(f.modelSet);
  }

  private static void setFeature(ModelService.Session s, EObject o, org.eclipse.emf.ecore.EStructuralFeature f,
      Object value) {
    org.eclipse.gmf.runtime.emf.type.core.requests.SetRequest req =
        new org.eclipse.gmf.runtime.emf.type.core.requests.SetRequest(s.domain, o, f, value);
    ICommand c = ElementEditServiceUtils.getCommandProvider(o).getEditCommand(req);
    s.stack().execute(GMFtoEMFCommandWrapper.wrap(c));
  }
}
