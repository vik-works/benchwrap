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

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Ids;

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
    /** the model explorer's label provider (icons), looked up lazily */
    org.eclipse.jface.viewers.ILabelProvider labels;
    /** headless: stands in for Papyrus' ResourceUpdateService (outside changes of the files) */
    final FileWatch fileWatch;

    Session(String di, ServicesRegistry registry, ModelSet modelSet, IEditorPart editor) throws ServiceException {
      this.di = di;
      this.registry = registry;
      this.modelSet = modelSet;
      this.domain = registry.getService(TransactionalEditingDomain.class);
      this.editor = editor;
      this.fileWatch = editor == null ? FileWatch.install(this) : null;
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
          // "model" is the contract's handle name (core/docs/puppet-api.md §2.2); "aird" and "di" are aliases
          IFile f = ResourcesPlugin.getWorkspace().getRoot().getFile(new Path(di));
          out.add(Json.obj("model", di, "aird", di, "di", di, "open", s != null, "editor", s != null && s.editor != null,
              "project", p.getName(), "name", f.getFullPath().removeFileExtension().lastSegment(), "fragment",
              isFragment(f)));
        }
      }
    }
    return out;
  }

  /**
   * Whether a .di is the sash file of a controlled fragment, not a root model: some other .uml of its project holds
   * its .uml's root through a containment proxy ({@code <packagedElement href="Sub.uml#id"/>}). Read as text, without
   * loading the models (so /models stays cheap); Papyrus itself only knows this once the parent model is loaded.
   */
  static boolean isFragment(IFile di) {
    String stem = di.getFullPath().removeFileExtension().lastSegment();
    java.util.regex.Pattern containment = java.util.regex.Pattern.compile(
        "<(packagedElement|nestedPackage|packagedElements|ownedElement)\\b[^>]*href=\"(?:[^\"]*/)?"
            + java.util.regex.Pattern.quote(URI.encodeSegment(stem, false)) + "\\.uml#");
    try {
      for (IResource r : di.getParent().members()) {
        if (r instanceof IFile && "uml".equals(r.getFileExtension())
            && !r.getFullPath().removeFileExtension().lastSegment().equals(stem)) {
          String text = java.nio.file.Files.readString(r.getLocation().toFile().toPath());
          if (containment.matcher(text).find()) {
            return true;
          }
        }
      }
    } catch (CoreException | java.io.IOException | RuntimeException e) {
      return false;
    }
    return false;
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
    RenderOps.warmUp(s, Integer.getInteger("puppet.warmUpDiagrams", 100));
    ChangeRecorder.attach(s);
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
    registerNoEditor(reg);
    return new Session(di, reg, ms, null);
  }

  /**
   * Headless, nothing provides Papyrus' IMultiDiagramEditor service, and Papyrus' diagram edit part asks for it on
   * every refresh only to learn the active nested editor; each refresh then logs a ServiceNotFoundException with its
   * stack. Register a stand-in that has no active editor (and answers null/false/0 to everything else), which is what
   * the edit part handles anyway. Off with {@code -Dpuppet.noEditorStub=true}.
   */
  static void registerNoEditor(ServicesRegistry reg) {
    if (Boolean.getBoolean("puppet.noEditorStub")) {
      return;
    }
    try {
      reg.getService(IMultiDiagramEditor.class);
      return; // a real one
    } catch (ServiceException expected) {
      // none: add the stand-in
    }
    Object stub = java.lang.reflect.Proxy.newProxyInstance(ModelService.class.getClassLoader(),
        new Class<?>[] { IMultiDiagramEditor.class }, (proxy, m, args) -> {
          switch (m.getName()) {
          case "equals":
            return proxy == args[0];
          case "hashCode":
            return System.identityHashCode(proxy);
          case "toString":
            return "headless puppet: no editor";
          case "getServicesRegistry":
            return reg;
          default:
            Class<?> r = m.getReturnType();
            return r.isPrimitive() && r != void.class ? java.lang.reflect.Array.get(java.lang.reflect.Array.newInstance(r, 1), 0)
                : null;
          }
        });
    try {
      reg.add(IMultiDiagramEditor.class, 1, stub);
      reg.startServicesByClassKeys(IMultiDiagramEditor.class);
      PuppetApplication.log("editor stand-in registered: " + reg.getService(IMultiDiagramEditor.class));
    } catch (ServiceException e) {
      PuppetApplication.log("could not register the editor stand-in: " + e);
    } catch (RuntimeException e) {
      PuppetApplication.log("could not register the editor stand-in: " + e);
      e.printStackTrace();
    }
  }

  static Object close(String di) throws Exception {
    Session s = session(di);
    sessions.remove(di);
    ChangeRecorder.detach(s);
    RenderOps.disposeAll(s);
    if (s.fileWatch != null) {
      s.fileWatch.uninstall();
    }
    if (s.editor != null) {
      s.editor.getSite().getPage().closeEditor(s.editor, false);
    } else {
      s.registry.disposeRegistry();
    }
    return Json.obj("closed", di);
  }

  private static Object describe(Session s, long ms) {
    return Json.obj("model", s.di, "aird", s.di, "di", s.di, "openMs", ms, "representations", diagramsOf(s).size(), "editor", s.editor != null, "resources",
        s.modelSet.getResources().size(), "diagrams", diagramsOf(s).size(), "root", item(s, root(s)));
  }

  static Object save(String di) throws Exception {
    Session s = session(di);
    ChangeFeed.flush();
    long seq = ChangeFeed.currentSeq();
    long t = System.nanoTime();
    write(s.modelSet);
    return Json.obj("saved", di, "seq", seq, "ms", (System.nanoTime() - t) / 1_000_000, "interactions",
        Ui.drainEvents());
  }

  /** Save a model set's files; their workspace deltas are the puppet's own, not an outside change ({@link FileWatch}). */
  static void write(ModelSet ms) throws java.io.IOException {
    FileWatch.saving = true;
    Runnable expected = expectOwnSave(ms);
    try {
      ms.save(new NullProgressMonitor());
    } finally {
      expected.run();
      FileWatch.saving = false;
    }
  }

  /**
   * Keeps Sirius from taking our own save for an outside change. Papyrus' model set carries Sirius' {@code
   * ResourceSetSync}, whose clients hear the workspace deltas of its files; it recognises only saves made through its
   * own {@code save}. For Papyrus' {@code ModelSet.save} Sirius' {@code SessionResourcesSynchronizer} reloaded the
   * written resource in a command of its own (the "housekeeping" operation after every {@code /save}), resolving every
   * cross reference and refreshing every view on the way: 1–1.5 s per save with a few diagrams, past the UI thread's
   * 60 s with 30 sequence diagrams (stress_sequence.py). Sirius' own way ({@code savedResources}, consumed by the first
   * delta of a file) did not hold: a large file is written in several flushes, each a delta, and later ones arrive with
   * other statuses. So the session synchronizers are taken off the sync's clients while the files are written and put
   * back after (reflection: sirius.common is not a dependency). Answers what puts them back.
   */
  @SuppressWarnings("unchecked")
  private static Runnable expectOwnSave(ModelSet ms) {
    try {
      for (Object a : ms.eAdapters()) {
        if (!a.getClass().getName().endsWith("ResourceSetSync$MarkerAdapter")) {
          continue;
        }
        java.lang.reflect.Method getSync = a.getClass().getDeclaredMethod("getSync");
        getSync.setAccessible(true); // a nested class of ResourceSetSync, not public
        Object sync = getSync.invoke(a);
        java.lang.reflect.Field f = sync.getClass().getDeclaredField("clients");
        f.setAccessible(true);
        List<Object> clients = (List<Object>) f.get(sync);
        List<Object> parked = new ArrayList<>();
        for (Object c : new ArrayList<>(clients)) {
          if (c.getClass().getName().endsWith("SessionResourcesSynchronizer")) {
            parked.add(c);
          }
        }
        clients.removeAll(parked);
        return () -> {
          for (Object c : parked) {
            if (!clients.contains(c)) {
              clients.add(c);
            }
          }
        };
      }
    } catch (ReflectiveOperationException | RuntimeException e) {
      if (!siriusSaveWarned) {
        siriusSaveWarned = true;
        PuppetApplication.log("Sirius resource sync not kept from our saves: " + e);
      }
    }
    return () -> {
    };
  }

  private static boolean siriusSaveWarned;

  /** Undo the top of the model's command stack (anonymous undo; per-user undo is {@link benchwrap.puppet.core.Undo}). */
  static Object undo(String di) {
    Session s = session(di);
    Object[] r = StackGroups.undo(s); // the whole request on top (Papyrus may push several operations for one)
    return Json.obj("undone", r[0] != null, "label", r[0], "housekeeping", r[1], "operations", r[2], "interactions",
        Ui.drainEvents());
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
    if (o.eResource() != null || org.eclipse.emf.ecore.util.EcoreUtil.getID(o) != null) {
      return Ids.id(o); // the EMF id, else the URI fragment
    }
    return DetachedIds.of(o); // just deleted: XMI resources remember the id of detached objects (for undo)
  }

  /** XMLResourceImpl keeps the xmi:ids of detached objects (so an undo restores them); read them for the feed. */
  private static final class DetachedIds extends org.eclipse.emf.ecore.xmi.impl.XMLResourceImpl {
    static String of(EObject o) {
      return DETACHED_EOBJECT_TO_ID_MAP.get(o);
    }
  }

  static String name(EObject o) {
    o = ChangeRecorder.base(o);
    if (o instanceof NamedElement) {
      return ((NamedElement) o).getName();
    }
    if (o instanceof Diagram) {
      return ((Diagram) o).getName();
    }
    if (o instanceof org.eclipse.uml2.uml.Comment) {
      String b = ((org.eclipse.uml2.uml.Comment) o).getBody();
      return b == null ? null : b.length() > 60 ? b.substring(0, 60) + "…" : b;
    }
    return null;
  }

  /** The metaclass, or for a stereotyped element its first applied stereotype (Block, Requirement, ...). */
  static String typeName(EObject o) {
    if (o instanceof Element) {
      List<Stereotype> st = ((Element) o).getAppliedStereotypes();
      if (!st.isEmpty()) {
        return st.get(0).getName();
      }
    }
    return o.eClass().getName();
  }

  /** Short reference: what Capella's Ref is ({id, name, type, icon}). */
  static Map<String, Object> ref(Session s, EObject o) {
    return Json.obj("id", id(o), "name", name(o), "type", typeName(o), "icon", Icons.key(s, o));
  }

  /**
   * Find an element by its xmi:id in the model's workspace resources (.uml, .notation, .di, fragments, imported
   * models), then in the others (profiles and libraries from pathmap:// or plugins), which the tree shows on request.
   */
  static EObject find(Session s, String id) {
    List<Resource> rs = new ArrayList<>(s.modelSet.getResources());
    for (Resource r : rs) {
      if (r.getURI().isPlatformResource()) {
        EObject o = r.getEObject(id);
        if (o != null) {
          return o;
        }
      }
    }
    for (Resource r : rs) {
      if (!r.getURI().isPlatformResource() && r.isLoaded()) {
        EObject o = r.getEObject(id);
        if (o != null) {
          return o;
        }
      }
    }
    throw new IllegalArgumentException("no object " + id);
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

  static List<String> stereotypes(EObject o) {
    List<String> st = new ArrayList<>();
    if (o instanceof Element) {
      for (Stereotype t : ((Element) o).getAppliedStereotypes()) {
        st.add(t.getQualifiedName());
      }
    }
    return st;
  }

  /** A tree row in the Capella puppet's shape ({kind:object, id, name, type, childCount, icon}) plus UML extras. */
  static Map<String, Object> item(Session s, EObject o) {
    if (o == null) {
      return null;
    }
    Map<String, Object> m = new LinkedHashMap<>();
    m.put("kind", "object");
    m.put("id", id(o));
    String n = name(o);
    m.put("name", n == null || n.isEmpty() ? Icons.text(s, o) : n);
    m.put("type", typeName(o));
    m.put("childCount", children(o).size() + ownedDiagrams(s, o).size());
    m.put("icon", Icons.key(s, o));
    m.put("metaclass", o.eClass().getName());
    m.put("stereotypes", stereotypes(o));
    m.put("resource", ResourceOps.uri(o)); // the file it lives in (model federation: fragments, imports, profiles)
    return m;
  }

  /** A diagram as a tree row / representation reference ({kind:representation, id = diagram uid, name, type}). */
  static Map<String, Object> repItem(Session s, Diagram d) {
    return Json.obj("kind", "representation", "id", id(d), "name", d.getName(), "type", kindName(d), "icon",
        Icons.key(s, d), "childCount", 0, "resource", ResourceOps.uri(d));
  }

  /** Diagrams shown under an element in the model explorer: those it owns (Papyrus' owner, else the context). */
  static List<Diagram> ownedDiagrams(Session s, EObject o) {
    List<Diagram> out = new ArrayList<>();
    for (Diagram d : diagramsOf(s)) {
      EObject owner = DiagramUtils.getOwner(d);
      if ((owner != null ? owner : d.getElement()) == o) {
        out.add(d);
      }
    }
    return out;
  }

  /**
   * Lazy tree, Capella's shape: {parent, offset, total, hidden, items}. No id: the model root, then the roots of the
   * resources in {@code external} (csv of resource URIs, or "all": imported models, profiles, libraries). Children of
   * an element: its owned elements (not profile applications), then the diagrams it owns.
   */
  static Object tree(String di, String id, int offset, int limit, String external) {
    Session s = session(di);
    List<Map<String, Object>> all = new ArrayList<>();
    if (id == null || id.isEmpty()) {
      if (root(s) != null) {
        all.add(item(s, root(s)));
      }
      all.addAll(ResourceOps.externalRoots(s, external)); // imports, profiles, libraries the client asked to see
    } else {
      EObject o = find(s, id);
      for (EObject c : children(o)) {
        all.add(item(s, c));
      }
      for (Diagram d : ownedDiagrams(s, o)) {
        all.add(repItem(s, d));
      }
    }
    List<Object> items = new ArrayList<>(all.subList(Math.min(offset, all.size()), Math.min(all.size(), offset + limit)));
    return Json.obj("parent", id == null || id.isEmpty() ? null : id, "offset", offset, "total", all.size(), "hidden",
        0, "items", items);
  }

  /** Internal helper (sample building): set a name through the edit service, as its own command. */
  static void rename(Session s, EObject o, String name) {
    SetRequest req = new SetRequest(s.domain, o, org.eclipse.uml2.uml.UMLPackage.Literals.NAMED_ELEMENT__NAME, name);
    IElementEditService svc = ElementEditServiceUtils.getCommandProvider(o);
    ICommand cmd = svc == null ? null : svc.getEditCommand(req);
    if (cmd == null || !cmd.canExecute()) {
      throw new IllegalStateException("cannot rename " + id(o));
    }
    s.stack().execute(GMFtoEMFCommandWrapper.wrap(cmd));
  }

  // ---------------------------------------------------------------- diagrams

  static List<Diagram> diagramsOf(Session s) {
    List<Diagram> out = new ArrayList<>();
    for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
      if (r.getURI().isPlatformResource() && "notation".equals(r.getURI().fileExtension())
          && ResourceOps.ownDiagrams(s, r)) {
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
      out.add(describe(s, d));
    }
    return out;
  }

  static String kindId(Diagram d) {
    var style = DiagramUtils.getPapyrusDiagramStyle(d);
    return style == null ? null : style.getDiagramKindId();
  }

  static RepresentationKind kind(Diagram d) {
    String kindId = kindId(d);
    return kindId == null ? null : ArchitectureDomainManager.getInstance().getRepresentationKindById(kindId);
  }

  /** The representation kind's name ("SysML 1.6 Block Definition Diagram"), else the GMF type. */
  static String kindName(Diagram d) {
    RepresentationKind k = kind(d);
    return k != null && k.getName() != null ? k.getName() : d.getType();
  }

  /**
   * Capella's /diagrams item ({uid, name, kind, diagram, loaded, targetId, icon}); kind = the representation kind's
   * name. Extras: kindId, shortKind, gmfType, ownerId, nodes, edges.
   */
  static Map<String, Object> describe(Session s, Diagram d) {
    String kindId = kindId(d);
    RepresentationKind kind = kind(d);
    EObject owner = DiagramUtils.getOwner(d);
    Map<String, Object> m = new LinkedHashMap<>();
    m.put("uid", id(d));
    m.put("name", d.getName());
    m.put("kind", kindName(d));
    m.put("diagram", true);
    m.put("loaded", true);
    m.put("targetId", id(d.getElement()));
    m.put("icon", Icons.key(s, d));
    m.put("kindId", kindId);
    m.put("shortKind", shortKind(kindId, d.getType()));
    m.put("gmfType", d.getType());
    m.put("gmf", kind == null || kind instanceof PapyrusDiagram); // the GMF (notation) family, not Sirius
    m.put("ownerId", owner == null ? id(d.getElement()) : id(owner));
    m.put("nodes", d.getChildren().size());
    m.put("edges", d.getEdges().size());
    return m;
  }

  /** "org.eclipse.papyrus.sysml16.diagram.blockdefinition" -> "BlockDefinition"; else the GMF type. */
  static String shortKind(String kindId, String gmfType) {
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
