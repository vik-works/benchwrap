// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.io.File;
import java.lang.management.ManagementFactory;
import java.lang.management.MemoryMXBean;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.core.resources.IFile;
import org.eclipse.core.resources.IProject;
import org.eclipse.core.resources.IProjectDescription;
import org.eclipse.core.resources.IResource;
import org.eclipse.core.resources.IWorkspace;
import org.eclipse.core.resources.ResourcesPlugin;
import org.eclipse.core.runtime.CoreException;
import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.core.runtime.Path;
import org.eclipse.emf.common.command.CommandStack;
import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.gmf.runtime.common.core.command.ICommand;
import org.eclipse.gmf.runtime.emf.type.core.requests.SetRequest;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.papyrus.infra.architecture.ArchitectureDomainManager;
import org.eclipse.papyrus.infra.core.architecture.RepresentationKind;
import org.eclipse.papyrus.infra.core.resource.ModelSet;
import org.eclipse.papyrus.infra.core.services.ExtensionServicesRegistry;
import org.eclipse.papyrus.infra.core.services.ServiceException;
import org.eclipse.papyrus.infra.core.services.ServicesRegistry;
import org.eclipse.papyrus.infra.emf.gmf.command.GMFtoEMFCommandWrapper;
import org.eclipse.papyrus.infra.gmfdiag.common.model.NotationUtils;
import org.eclipse.papyrus.infra.gmfdiag.common.utils.DiagramUtils;
import org.eclipse.papyrus.infra.gmfdiag.representation.PapyrusDiagram;
import org.eclipse.papyrus.infra.services.edit.service.ElementEditServiceUtils;
import org.eclipse.papyrus.infra.services.edit.service.IElementEditService;
import org.eclipse.papyrus.infra.ui.editor.IMultiDiagramEditor;
import org.eclipse.papyrus.uml.tools.model.UmlUtils;
import org.eclipse.ui.IEditorPart;
import org.eclipse.ui.IWorkbenchPage;
import org.eclipse.ui.PlatformUI;
import org.eclipse.ui.ide.IDE;
import org.eclipse.uml2.uml.Element;
import org.eclipse.uml2.uml.NamedElement;
import org.eclipse.uml2.uml.ProfileApplication;
import org.eclipse.uml2.uml.Stereotype;

/**
 * Papyrus models. A model is a {@code .di} file; opening it builds a Papyrus {@link ServicesRegistry} with its
 * {@link ModelSet} (the .di/.uml/.notation resources) and the {@link TransactionalEditingDomain} every change goes
 * through. Two ways, both public API:
 * <ul>
 * <li>headless (default): {@link ExtensionServicesRegistry}, {@code ModelSet.loadModels}, {@code startRegistry}, the
 * way Papyrus' own "new model" wizard and diagram export do it, no editor;</li>
 * <li>{@code editor=true}: the Papyrus multi-diagram editor ({@code IDE.openEditor}), using its registry.</li>
 * </ul>
 * Every method here runs on the UI thread (see {@link Ui#call}).
 */
final class ModelService {

  static volatile long startupMillis = -1;

  static final class Session {
    final String di;
    final ServicesRegistry registry;
    final ModelSet modelSet;
    final TransactionalEditingDomain domain;
    final IEditorPart editor; // null when headless

    Session(String di, ServicesRegistry registry, ModelSet modelSet, IEditorPart editor) throws ServiceException {
      this.di = di;
      this.registry = registry;
      this.modelSet = modelSet;
      this.domain = registry.getService(TransactionalEditingDomain.class);
      this.editor = editor;
    }

    CommandStack stack() {
      return domain.getCommandStack();
    }
  }

  static final Map<String, Session> sessions = new LinkedHashMap<>();

  private ModelService() {
  }

  // ---------------------------------------------------------------- workspace

  static Object importProject(String dir) throws CoreException {
    IProject project = ensureProject(dir, null);
    return Json.obj("project", project.getName(), "models", dis(project));
  }

  /** Import the project at dir (its .project), or create one there named name. */
  static IProject ensureProject(String dir, String name) throws CoreException {
    File projectFile = new File(dir, ".project");
    IWorkspace ws = ResourcesPlugin.getWorkspace();
    IProjectDescription desc;
    if (projectFile.isFile()) {
      desc = ws.loadProjectDescription(new Path(projectFile.getAbsolutePath()));
    } else if (name != null) {
      desc = ws.newProjectDescription(name);
    } else {
      throw new IllegalArgumentException("no .project in " + dir);
    }
    IProject project = ws.getRoot().getProject(desc.getName());
    if (project.exists() && (project.getLocation() == null || !project.getLocation().toFile().isDirectory())) {
      project.delete(false, true, new NullProgressMonitor()); // stale workspace entry, its directory is gone
    }
    if (!project.exists()) {
      File defaultLocation = ws.getRoot().getLocation().append(desc.getName()).toFile();
      if (!defaultLocation.getAbsoluteFile().equals(new File(dir).getAbsoluteFile())) {
        desc.setLocation(new Path(new File(dir).getAbsolutePath()));
      }
      project.create(desc, new NullProgressMonitor());
    }
    if (!project.isOpen()) {
      project.open(new NullProgressMonitor());
    }
    project.refreshLocal(IResource.DEPTH_INFINITE, new NullProgressMonitor());
    return project;
  }

  static Object models() throws CoreException {
    List<Object> out = new ArrayList<>();
    for (IProject p : ResourcesPlugin.getWorkspace().getRoot().getProjects()) {
      if (p.isOpen()) {
        for (String di : dis(p)) {
          Session s = sessions.get(di);
          out.add(Json.obj("di", di, "open", s != null, "editor", s != null && s.editor != null));
        }
      }
    }
    return out;
  }

  private static List<String> dis(IProject p) throws CoreException {
    List<String> out = new ArrayList<>();
    p.accept(r -> {
      if (r instanceof IFile && "di".equals(r.getFileExtension())) {
        out.add(r.getFullPath().toString());
      }
      return true;
    });
    return out;
  }

  // ---------------------------------------------------------------- sessions

  static URI uri(String di) {
    return URI.createPlatformResourceURI(di, true);
  }

  static Session session(String di) {
    Session s = sessions.get(di);
    if (s == null) {
      throw new IllegalArgumentException("model not open: " + di);
    }
    return s;
  }

  static Object open(String di, boolean editor) throws Exception {
    if (sessions.containsKey(di)) {
      return describe(sessions.get(di), 0);
    }
    IFile file = ResourcesPlugin.getWorkspace().getRoot().getFile(new Path(di));
    if (!file.exists()) {
      throw new IllegalArgumentException("no such file in the workspace: " + di);
    }
    long t = System.nanoTime();
    Session s;
    if (editor) {
      IWorkbenchPage page = PlatformUI.getWorkbench().getActiveWorkbenchWindow().getActivePage();
      IEditorPart part = IDE.openEditor(page, file, "org.eclipse.papyrus.infra.core.papyrusEditor", true);
      if (!(part instanceof IMultiDiagramEditor)) {
        throw new IllegalStateException("not a Papyrus editor: " + part);
      }
      ServicesRegistry reg = ((IMultiDiagramEditor) part).getServicesRegistry();
      s = new Session(di, reg, reg.getService(ModelSet.class), part);
    } else {
      s = openHeadless(di);
    }
    sessions.put(di, s);
    return describe(s, (System.nanoTime() - t) / 1_000_000);
  }

  /** The registry Papyrus' new-model wizard builds: ModelSet first, then load, then the rest of the services. */
  static Session openHeadless(String di) throws Exception {
    ServicesRegistry reg = new ExtensionServicesRegistry(org.eclipse.papyrus.infra.core.Activator.PLUGIN_ID);
    try {
      reg.startServicesByClassKeys(ModelSet.class);
    } catch (ServiceException ignored) {
      // some services are not ready before the models are loaded: normal (the wizard ignores this too)
    }
    ModelSet ms = reg.getService(ModelSet.class);
    ms.loadModels(uri(di));
    try {
      reg.startRegistry();
    } catch (ServiceException e) {
      PuppetApplication.log("registry started with errors (UI services in headless mode): " + e.getMessage());
    }
    return new Session(di, reg, ms, null);
  }

  static Object close(String di) throws Exception {
    Session s = session(di);
    sessions.remove(di);
    if (s.editor != null) {
      s.editor.getSite().getPage().closeEditor(s.editor, false);
    } else {
      s.registry.disposeRegistry();
    }
    return Json.obj("closed", di);
  }

  private static Object describe(Session s, long ms) {
    return Json.obj("di", s.di, "openMs", ms, "editor", s.editor != null, "resources",
        s.modelSet.getResources().size(), "diagrams", diagramsOf(s).size(), "root", item(root(s)));
  }

  static Object save(String di) throws Exception {
    Session s = session(di);
    s.modelSet.save(new NullProgressMonitor());
    return Json.obj("saved", di);
  }

  static Object undo(String di) {
    Session s = session(di);
    boolean can = s.stack().canUndo();
    if (can) {
      s.stack().undo();
    }
    return Json.obj("undone", can);
  }

  // ---------------------------------------------------------------- elements

  static EObject root(Session s) {
    Resource uml = UmlUtils.getUmlResource(s.modelSet);
    return uml == null || uml.getContents().isEmpty() ? null : uml.getContents().get(0);
  }

  /**
   * The one id scheme: the element's ID attribute if its metaclass has one (UML elements have none), else its URI
   * fragment in its resource, which for Papyrus' XMI resources (.uml, .notation, .di) is the xmi:id. Diagrams and views
   * get the same treatment. Looked up again with {@code resource.getEObject(id)} ({@link #find}).
   */
  static String id(EObject o) {
    if (o == null) {
      return null;
    }
    String id = org.eclipse.emf.ecore.util.EcoreUtil.getID(o);
    if (id != null) {
      return id;
    }
    return o.eResource() == null ? null : o.eResource().getURIFragment(o);
  }

  /** Find an element by its xmi:id in any of the model's own resources (.uml, .notation, .di). */
  static EObject find(Session s, String id) {
    for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
      if (r.getURI().isPlatformResource()) {
        EObject o = r.getEObject(id);
        if (o != null) {
          return o;
        }
      }
    }
    throw new IllegalArgumentException("no element " + id);
  }

  /** Children as the model explorer shows them: owned UML elements (stereotype applications go on their base). */
  static List<EObject> children(EObject o) {
    List<EObject> out = new ArrayList<>();
    if (o instanceof Element) {
      for (Element c : ((Element) o).getOwnedElements()) {
        if (!(c instanceof ProfileApplication)) {
          out.add(c);
        }
      }
    }
    return out;
  }

  static Map<String, Object> item(EObject o) {
    if (o == null) {
      return null;
    }
    Map<String, Object> m = new LinkedHashMap<>();
    m.put("id", id(o));
    m.put("name", o instanceof NamedElement ? ((NamedElement) o).getName() : null);
    m.put("type", o.eClass().getName());
    List<String> st = new ArrayList<>();
    if (o instanceof Element) {
      for (Stereotype t : ((Element) o).getAppliedStereotypes()) {
        st.add(t.getQualifiedName());
      }
    }
    m.put("stereotypes", st);
    m.put("hasChildren", !children(o).isEmpty());
    return m;
  }

  static Object tree(String di, String id) {
    Session s = session(di);
    if (id == null || id.isEmpty()) {
      return List.of(item(root(s)));
    }
    List<Object> out = new ArrayList<>();
    for (EObject c : children(find(s, id))) {
      out.add(item(c));
    }
    return out;
  }

  /** Rename (or set another single-valued attribute) through Papyrus' edit service, on the model's command stack. */
  static Object set(String di, String id, String feature, String value) {
    Session s = session(di);
    EObject o = find(s, id);
    EStructuralFeature f = o.eClass().getEStructuralFeature(feature);
    if (f == null) {
      throw new IllegalArgumentException(o.eClass().getName() + " has no feature " + feature);
    }
    SetRequest req = new SetRequest(s.domain, o, f, value);
    IElementEditService svc = ElementEditServiceUtils.getCommandProvider(o);
    if (svc == null) {
      throw new IllegalStateException("no edit service for " + o.eClass().getName());
    }
    ICommand cmd = svc.getEditCommand(req);
    if (cmd == null || !cmd.canExecute()) {
      throw new IllegalStateException("set " + feature + " not executable on " + id);
    }
    s.stack().execute(GMFtoEMFCommandWrapper.wrap(cmd));
    return Json.obj("element", item(o), "canUndo", s.stack().canUndo());
  }

  // ---------------------------------------------------------------- diagrams

  static List<Diagram> diagramsOf(Session s) {
    List<Diagram> out = new ArrayList<>();
    for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
      if (r.getURI().isPlatformResource() && "notation".equals(r.getURI().fileExtension())) {
        for (EObject o : r.getContents()) {
          if (o instanceof Diagram) {
            out.add((Diagram) o);
          }
        }
      }
    }
    return out;
  }

  static Diagram diagram(Session s, String uid) {
    for (Diagram d : diagramsOf(s)) {
      if (uid.equals(id(d))) {
        return d;
      }
    }
    throw new IllegalArgumentException("no diagram " + uid);
  }

  static Object diagrams(String di) {
    Session s = session(di);
    List<Object> out = new ArrayList<>();
    for (Diagram d : diagramsOf(s)) {
      out.add(describe(d));
    }
    return out;
  }

  static Map<String, Object> describe(Diagram d) {
    var style = DiagramUtils.getPapyrusDiagramStyle(d);
    String kindId = style == null ? null : style.getDiagramKindId();
    RepresentationKind kind = kindId == null ? null : ArchitectureDomainManager.getInstance().getRepresentationKindById(kindId);
    EObject owner = DiagramUtils.getOwner(d);
    Map<String, Object> m = new LinkedHashMap<>();
    m.put("uid", id(d));
    m.put("name", d.getName());
    m.put("type", shortKind(kindId, d.getType()));
    m.put("kind", kindId);
    m.put("kindName", kind == null ? null : kind.getName());
    m.put("gmfType", d.getType());
    m.put("gmf", kind == null || kind instanceof PapyrusDiagram); // the GMF (notation) family, not Sirius
    m.put("context", item(d.getElement()));
    m.put("owner", owner == null || owner == d.getElement() ? null : item(owner));
    m.put("nodes", d.getChildren().size());
    m.put("edges", d.getEdges().size());
    return m;
  }

  /** "org.eclipse.papyrus.sysml16.diagram.blockdefinition" -> "BlockDefinition"; else the GMF type. */
  private static String shortKind(String kindId, String gmfType) {
    if (kindId != null) {
      switch (kindId.substring(kindId.lastIndexOf('.') + 1)) {
      case "blockdefinition": return "BlockDefinition";
      case "internalblock": return "InternalBlock";
      case "parametric": return "Parametric";
      case "requirement": return "Requirement";
      case "package": return "Package";
      case "activity": return "Activity";
      case "sequence": return "Sequence";
      case "stateMachine": return "StateMachine";
      case "useCase": return "UseCase";
      default: break;
      }
    }
    return gmfType;
  }

  static Resource notation(Session s) {
    return NotationUtils.getNotationResource(s.modelSet);
  }

  // ---------------------------------------------------------------- stats

  static Map<String, Object> stats() {
    MemoryMXBean mem = ManagementFactory.getMemoryMXBean();
    long calls = Ui.calls.get();
    return Json.obj( //
        "startupMs", startupMillis, //
        "heapUsedMb", mem.getHeapMemoryUsage().getUsed() / (1024 * 1024), //
        "heapCommittedMb", mem.getHeapMemoryUsage().getCommitted() / (1024 * 1024), //
        "openModels", sessions.size(), //
        "uiCalls", calls, //
        "uiAvgQueueMs", calls == 0 ? 0 : Ui.queueNanos.get() / calls / 1_000_000.0, //
        "uiAvgWorkMs", calls == 0 ? 0 : Ui.workNanos.get() / calls / 1_000_000.0, //
        "threads", Thread.activeCount());
  }
}
