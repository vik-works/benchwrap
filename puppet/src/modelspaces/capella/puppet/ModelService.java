// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.io.File;
import java.lang.management.ManagementFactory;
import java.lang.management.MemoryMXBean;
import java.nio.file.Files;
import java.util.ArrayList;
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
import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.sirius.business.api.dialect.DialectManager;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.business.api.session.SessionManager;
import org.eclipse.sirius.common.tools.api.resource.ImageFileFormat;
import org.eclipse.sirius.diagram.description.DiagramDescription;
import org.eclipse.sirius.ui.business.api.dialect.DialectUIManager;
import org.eclipse.sirius.ui.business.api.dialect.ExportFormat;
import org.eclipse.sirius.ui.business.api.dialect.ExportFormat.ExportDocumentFormat;
import org.eclipse.sirius.ui.business.api.dialect.ExportFormat.ScalingPolicy;
import org.eclipse.sirius.viewpoint.DRepresentation;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;
import org.eclipse.sirius.viewpoint.description.RepresentationDescription;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/** Model operations. Every method here must run on the UI thread (see {@link Ui#call}). */
final class ModelService {

  static volatile long startupMillis = -1;

  private ModelService() {
  }

  // ---------------------------------------------------------------- workspace

  static Object importProject(String dir) throws CoreException {
    File projectFile = new File(dir, ".project");
    if (!projectFile.isFile()) {
      throw new IllegalArgumentException("no .project in " + dir);
    }
    IWorkspace ws = ResourcesPlugin.getWorkspace();
    IProjectDescription desc = ws.loadProjectDescription(new Path(projectFile.getAbsolutePath()));
    IProject project = ws.getRoot().getProject(desc.getName());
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
    return Json.obj("project", project.getName(), "airds", airds(project));
  }

  static Object models() throws CoreException {
    List<Object> out = new ArrayList<>();
    for (IProject p : ResourcesPlugin.getWorkspace().getRoot().getProjects()) {
      if (!p.isOpen()) {
        continue;
      }
      for (String aird : airds(p)) {
        Session s = SessionManager.INSTANCE.getExistingSession(uri(aird));
        out.add(Json.obj("aird", aird, "open", s != null && s.isOpen()));
      }
    }
    return out;
  }

  private static List<String> airds(IProject p) throws CoreException {
    List<String> out = new ArrayList<>();
    p.accept(r -> {
      if (r instanceof IFile && "aird".equals(r.getFileExtension())) {
        out.add(r.getFullPath().toString());
      }
      return true;
    });
    return out;
  }

  // ---------------------------------------------------------------- sessions

  static URI uri(String airdWorkspacePath) {
    return URI.createPlatformResourceURI(airdWorkspacePath, true);
  }

  static Session session(String aird) {
    Session s = SessionManager.INSTANCE.getExistingSession(uri(aird));
    if (s == null || !s.isOpen()) {
      throw new IllegalArgumentException("session not open: " + aird);
    }
    return s;
  }

  static Object open(String aird) {
    long t = System.nanoTime();
    long heapBefore = usedHeap();
    Session s = SessionManager.INSTANCE.getSession(uri(aird), new NullProgressMonitor());
    if (s == null) {
      throw new IllegalArgumentException("no session for " + aird);
    }
    if (!s.isOpen()) {
      s.open(new NullProgressMonitor());
    }
    DiagramOps.configureUndo(s);
    ChangeRecorder.attach(s, aird);
    long ms = (System.nanoTime() - t) / 1_000_000;
    int reps = DialectManager.INSTANCE.getAllRepresentationDescriptors(s).size();
    return Json.obj("aird", aird, "openMs", ms, "representations", reps, "heapDeltaMbNoGc",
        (usedHeap() - heapBefore) / (1024 * 1024));
  }

  static Object close(String aird) {
    Session s = session(aird);
    org.eclipse.emf.transaction.TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    ChangeRecorder.detach(s);
    s.close(new NullProgressMonitor());
    // Offscreen export edit parts register the domain with GMF's static DiagramEventBroker registry; desktop editors
    // unregister on close, the puppet has to do it, or one render pins the whole notation model after close.
    org.eclipse.gmf.runtime.diagram.core.listener.DiagramEventBroker.stopListening(domain);
    return Json.obj("closed", aird);
  }

  // ---------------------------------------------------------------- diagrams

  static Object diagrams(String aird) {
    Session s = session(aird);
    List<Object> out = new ArrayList<>();
    for (DRepresentationDescriptor d : DialectManager.INSTANCE.getAllRepresentationDescriptors(s)) {
      RepresentationDescription rd = d.getDescription();
      EObject target = d.getTarget();
      out.add(Json.obj( //
          "uid", d.getUid(), //
          "name", d.getName(), //
          "kind", rd == null ? null : rd.getName(), //
          "diagram", rd instanceof DiagramDescription, //
          "loaded", d.isLoadedRepresentation(), //
          "targetId", target == null ? null : EcoreUtil.getID(target), //
          "icon", Icons.key(d)));
    }
    return out;
  }

  static DRepresentationDescriptor descriptor(Session s, String uid) {
    for (DRepresentationDescriptor d : DialectManager.INSTANCE.getAllRepresentationDescriptors(s)) {
      if (uid.equals(d.getUid())) {
        return d;
      }
    }
    throw new IllegalArgumentException("no representation " + uid);
  }

  static byte[] svg(String aird, String uid) throws Exception {
    Session s = session(aird);
    DRepresentation rep = descriptor(s, uid).getRepresentation();
    if (rep == null) {
      throw new IllegalStateException("representation could not be loaded: " + uid);
    }
    if (rep instanceof org.eclipse.sirius.diagram.DDiagram) {
      DiagramOps.ensureFresh(s, (org.eclipse.sirius.diagram.DDiagram) rep);
    }
    File tmp = File.createTempFile("puppet-", ".svg");
    try {
      ExportFormat fmt = new ExportFormat(ExportDocumentFormat.NONE, ImageFileFormat.SVG, ScalingPolicy.NO_SCALING);
      DialectUIManager.INSTANCE.export(rep, s, new Path(tmp.getAbsolutePath()), fmt, new NullProgressMonitor(), false);
      DiagramOps.disposeRenderOperations(s);
      return Files.readAllBytes(tmp.toPath());
    } finally {
      tmp.delete();
    }
  }

  // ---------------------------------------------------------------- stats

  static long usedHeap() {
    Runtime r = Runtime.getRuntime();
    return r.totalMemory() - r.freeMemory();
  }

  static Map<String, Object> stats() {
    MemoryMXBean mem = ManagementFactory.getMemoryMXBean();
    long calls = Ui.calls.get();
    return Json.obj( //
        "mode", PuppetApplication.mode, //
        "startupMs", startupMillis, //
        "heapUsedMb", mem.getHeapMemoryUsage().getUsed() / (1024 * 1024), //
        "heapCommittedMb", mem.getHeapMemoryUsage().getCommitted() / (1024 * 1024), //
        "nonHeapUsedMb", mem.getNonHeapMemoryUsage().getUsed() / (1024 * 1024), //
        "openSessions", SessionManager.INSTANCE.getSessions().size(), //
        "uiCalls", calls, //
        "uiAvgQueueMs", calls == 0 ? 0 : Ui.queueNanos.get() / calls / 1_000_000.0, //
        "uiAvgWorkMs", calls == 0 ? 0 : Ui.workNanos.get() / calls / 1_000_000.0, //
        "threads", Thread.activeCount());
  }
}
