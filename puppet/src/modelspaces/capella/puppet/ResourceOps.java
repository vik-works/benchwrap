// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EPackage;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.resource.ResourceSet;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.common.tools.api.resource.ResourceSetSync;
import org.eclipse.sirius.ecore.extender.business.api.permission.IPermissionAuthority;
import org.eclipse.sirius.ecore.extender.business.api.permission.PermissionAuthorityRegistry;
import org.eclipse.sirius.viewpoint.DAnalysis;
import org.polarsys.capella.common.libraries.AccessPolicy;
import org.polarsys.capella.common.libraries.ILibraryManager;
import org.polarsys.capella.common.libraries.IModel;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Resources;
import benchwrap.puppet.core.Ui;

/**
 * Model federation: which resources make up an open model (the main .capella, its .capellafragments, referenced
 * Capella libraries, the .aird and its .airdfragments), whether each can be edited here and whether it has unsaved
 * changes. Edits to elements of read-only resources are refused up front ({@link #checkWritable}) instead of letting
 * Capella roll the transaction back at commit time, so clients get a clear 403 naming the resource. UI thread.
 */
final class ResourceOps {

  private static final int MAX_ROOTS = 20;

  /** 403: the element lives in a resource this session must not change (the body lists the data last). */
  static final class ReadOnly extends Resources.ReadOnly {
    private static final long serialVersionUID = 1L;

    ReadOnly(String message, Map<String, Object> data) {
      super(message, data);
    }

    @Override
    public Map<String, Object> body(String trace) {
      return Json.obj("error", getMessage(), "trace", trace, "interactions", Ui.drainEvents(), "readOnly", data);
    }
  }

  private ResourceOps() {
  }

  /** {@code GET /resources}: the model's resources, model first, then fragments, libraries, diagram resources. */
  static Object resources(String aird) {
    Session s = ModelService.session(aird);
    Resource sessionResource = s.getSessionResource();
    URI mainUri = sessionResource.getURI().trimFileExtension().appendFileExtension("capella");
    Resource main = null;
    Set<Resource> semantic = new LinkedHashSet<>(s.getSemanticResources());
    for (Resource r : semantic) {
      if (r.getURI().equals(mainUri)) {
        main = r;
      }
    }
    if (main == null) { // .capella renamed apart from its .aird: first semantic resource of the aird's project
      for (Resource r : semantic) {
        if (r.getURI().isPlatformResource() && sessionResource.getURI().isPlatformResource()
            && r.getURI().segment(1).equals(sessionResource.getURI().segment(1))
            && "capella".equals(r.getURI().fileExtension())) {
          main = r;
          break;
        }
      }
    }
    Set<Resource> session = new LinkedHashSet<>(s.getAllSessionResources());
    // Sirius keeps controlled resources (.capellafragment) out of getSemanticResources(): scan the whole resource set
    List<Resource> all = new ArrayList<>(sessionResource.getResourceSet().getResources());
    for (Resource r : all) {
      if (!session.contains(r) && r.isLoaded() && !infrastructure(r)
          && (parentResource(r) != null || "capella".equals(r.getURI().fileExtension()))) {
        semantic.add(r);
      }
    }
    // airdfragments are referenced (not contained) by the analysis that uses them
    Map<Resource, Resource> analysisParent = new HashMap<>();
    for (Resource r : session) {
      for (EObject root : r.getContents()) {
        if (root instanceof DAnalysis) {
          for (DAnalysis ref : ((DAnalysis) root).getReferencedAnalysis()) {
            if (ref.eResource() != null && ref.eResource() != r) {
              analysisParent.putIfAbsent(ref.eResource(), r);
            }
          }
        }
      }
    }
    List<Object> models = new ArrayList<>();
    List<Object> fragments = new ArrayList<>();
    List<Object> libraries = new ArrayList<>();
    List<Object> diagrams = new ArrayList<>();
    for (Resource r : semantic) {
      if (infrastructure(r) || session.contains(r)) {
        continue;
      }
      Resource parent = parentResource(r);
      if (r == main) {
        models.add(describe(s, r, "model", null));
      } else if (parent != null) {
        fragments.add(describe(s, r, "fragment", parent.getURI()));
      } else {
        libraries.add(describe(s, r, "library", null));
      }
    }
    for (Resource r : session) {
      Resource parent = r == sessionResource ? main : analysisParent.getOrDefault(r, sessionResource);
      diagrams.add(describe(s, r, "diagrams", parent == null ? null : parent.getURI()));
    }
    List<Object> out = new ArrayList<>(models);
    out.addAll(fragments);
    out.addAll(libraries);
    out.addAll(diagrams);
    return Json.obj("model", aird, "resources", out);
  }

  private static Map<String, Object> describe(Session s, Resource r, String kind, URI parent) {
    List<Object> roots = new ArrayList<>();
    for (EObject o : r.getContents()) {
      if (roots.size() >= MAX_ROOTS) {
        break;
      }
      roots.add(ModelTree.ref(o));
    }
    Map<String, Object> m = Json.obj("uri", r.getURI().toString(), "path", path(r), "kind", kind, "readOnly",
        readOnlyReason(s, r) != null, "dirty", dirty(r), "roots", roots);
    if (parent != null) {
      m.put("parent", parent.toString());
    }
    return m;
  }

  /**
   * Plugin resources (odesigns, metamodels, Sirius' environment) are tooling, not part of the model; so is the
   * project's .afm (Kitalpha viewpoint metadata: which viewpoints the model uses), although Capella loads it next to
   * the model.
   */
  private static boolean infrastructure(Resource r) {
    URI u = r.getURI();
    if (u == null || u.isPlatformPlugin() || "environment".equals(u.scheme()) || "odesign".equals(u.fileExtension())
        || "afm".equals(u.fileExtension())
        || EPackage.Registry.INSTANCE.containsKey(u.toString())) {
      return true;
    }
    return !r.getContents().isEmpty() && r.getContents().get(0) instanceof EPackage;
  }

  /**
   * Generic EMF control/fragmentation: a resource whose root is contained by an object in another resource is a
   * fragment of that resource.
   */
  private static Resource parentResource(Resource r) {
    if (r.getContents().isEmpty()) {
      return null;
    }
    EObject c = r.getContents().get(0).eContainer();
    return c == null || c.eResource() == null || c.eResource() == r ? null : c.eResource();
  }

  static String path(Resource r) {
    return Resources.path(r);
  }

  /**
   * Unsaved changes. EMF's {@link Resource#isModified()} only works when modification tracking is on, which Sirius does
   * not switch on for session resources; Sirius tracks per-resource state itself in {@link ResourceSetSync} (what
   * {@code Session.save} consults), so both are asked.
   */
  static boolean dirty(Resource r) {
    if (r.isModified()) {
      return true;
    }
    ResourceSetSync.ResourceStatus st = ResourceSetSync.getStatus(r);
    return st == ResourceSetSync.ResourceStatus.CHANGED || st == ResourceSetSync.ResourceStatus.CONFLICTING_CHANGED;
  }

  /**
   * Why {@code r} must not be edited in this session, or null if it may. In order: not a workspace resource (Capella
   * can only save platform:/resource URIs); the editing domain says so (Capella's domain answers false for all Capella
   * resources and lets a pre-commit listener check files out, so this mostly catches non-Capella resources); the file
   * is read-only on disk (URIConverter attribute, via Sirius); Sirius' permission authority (locks, e.g. a
   * collaboration server) refuses the root; Capella's library manager gives the model read-only access to the
   * library holding it (enforced by Capella only at commit, by rollback).
   */
  static String readOnlyReason(Session s, Resource r) {
    if (r == null || r.getURI() == null) {
      return null;
    }
    if (!r.getURI().isPlatformResource()) {
      return "not a workspace resource";
    }
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    if (domain.isReadOnly(r)) {
      return "editing domain";
    }
    if (ResourceSetSync.isReadOnly(r)) {
      return "file is read-only";
    }
    if (!r.getContents().isEmpty()) {
      String why = instanceReason(s, r.getContents().get(0));
      if (why != null) {
        return why;
      }
    }
    return null;
  }

  /** Per-object rules: Sirius permission authority and Capella library access policy. */
  private static String instanceReason(Session s, EObject o) {
    ResourceSet rs = s.getTransactionalEditingDomain().getResourceSet();
    IPermissionAuthority pa = PermissionAuthorityRegistry.getDefault().getPermissionAuthority(rs);
    if (pa != null && !pa.canEditInstance(o)) {
      return "permission authority";
    }
    if (!(o instanceof DAnalysis) && o.eResource() != null && !s.getAllSessionResources().contains(o.eResource())) {
      try {
        IModel own = ILibraryManager.INSTANCE.getModel(s.getTransactionalEditingDomain());
        IModel holder = ILibraryManager.INSTANCE.getModel(o);
        if (own != null && holder != null && !own.equals(holder)
            && !own.getIdentifier().equals(holder.getIdentifier()) && own.getAccess(holder) == AccessPolicy.READ_ONLY) {
          return "library is referenced read-only";
        }
      } catch (RuntimeException e) { // library manager without a Capella model behind it
        return null;
      }
    }
    return null;
  }

  static boolean readOnly(Session s, EObject o) {
    return o.eResource() != null && (readOnlyReason(s, o.eResource()) != null || instanceReason(s, o) != null);
  }

  /**
   * Refuse to change {@code o} (and, when {@code alsoContainer}, its container, which a delete changes too) if it is
   * in a read-only resource. Call before building any command.
   */
  static void checkWritable(Session s, EObject o, boolean alsoContainer) {
    check(s, o, o);
    if (alsoContainer && o.eContainer() != null) {
      check(s, o, o.eContainer());
    }
  }

  private static void check(Session s, EObject subject, EObject o) {
    Resource r = o.eResource();
    if (r == null || !readOnly(s, o)) {
      return;
    }
    String name = DiagramOps.semanticName(subject);
    String id = org.eclipse.emf.ecore.util.EcoreUtil.getID(subject);
    String where = path(r) != null ? path(r) : r.getURI().toString();
    throw new ReadOnly("read-only: " + (name != null && !name.isEmpty() ? name : id) + " is in " + where
        + ", which is read-only", Json.obj("id", id, "resource", r.getURI().toString()));
  }
}
