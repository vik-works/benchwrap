// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.papyrus.uml.tools.model.UmlUtils;
import org.eclipse.uml2.uml.Element;
import org.eclipse.uml2.uml.Package;
import org.eclipse.uml2.uml.PackageImport;
import org.eclipse.uml2.uml.Profile;
import org.eclipse.uml2.uml.ProfileApplication;

/**
 * The model as a federation of files (/resources): what the session's {@link org.eclipse.papyrus.infra.core.resource.ModelSet}
 * holds, classified with generic EMF rules, plus the read-only guard of the mutating routes.
 * <ul>
 * <li>{@code model}: the .uml of the opened .di;</li>
 * <li>{@code fragment}: a resource whose root's container lives in another resource of the model (Papyrus "control":
 * a controlled package), {@code parent} = the resource it was controlled from;</li>
 * <li>{@code import}: another workspace .uml the model references (package imports, typed-by across models), loaded
 * read-only by Papyrus' referenced-model handler;</li>
 * <li>{@code profile} / {@code library}: pathmap (or plugin) resources: profiles (SysML, UML standard), model libraries
 * (UML primitive types, SysML libraries);</li>
 * <li>{@code diagrams}: .notation and .di (sash) files, {@code parent} = their .uml.</li>
 * </ul>
 * Read-only is the editing domain's answer ({@code isReadOnly(resource)}: Papyrus' ReadOnlyManager with its file
 * system, referenced-model and non-workspace handlers), i.e. exactly what Papyrus itself would refuse.
 */
final class ResourceOps {

  private static final int MAX_ROOTS = 20;

  /** 403: the element lives in a read-only resource (an imported model, a profile, a library). */
  static final class ReadOnly extends RuntimeException {
    private static final long serialVersionUID = 1L;
    final Map<String, Object> data;

    ReadOnly(String message, Map<String, Object> data) {
      super(message);
      this.data = data;
    }
  }

  private ResourceOps() {
  }

  static String uri(EObject o) {
    Resource r = o == null ? null : o.eResource();
    return r == null ? null : r.getURI().toString();
  }

  static boolean readOnly(ModelService.Session s, Resource r) {
    if (r == null) {
      return false;
    }
    try {
      return s.domain.isReadOnly(r);
    } catch (RuntimeException e) {
      return !r.getURI().isPlatformResource();
    }
  }

  static boolean readOnly(ModelService.Session s, EObject o) {
    return o != null && readOnly(s, o.eResource());
  }

  /** Refuse to change {@code o} (or create under it) when its resource is read-only; before any command runs. */
  static void guard(ModelService.Session s, EObject o, String action) {
    if (!readOnly(s, o)) {
      return;
    }
    Resource r = o.eResource();
    String where = r.getURI().isPlatformResource() ? r.getURI().toPlatformString(true) : r.getURI().toString();
    String what = ModelService.name(o);
    throw new ReadOnly("read-only: cannot " + action + " “" + (what == null || what.isEmpty() ? ModelService.id(o)
        : what) + "”, it is in " + where + " (" + kind(s, r, main(s)) + "), which is read-only in this model",
        Json.obj("id", ModelService.id(o), "resource", r.getURI().toString(), "kind", kind(s, r, main(s))));
  }

  static Resource main(ModelService.Session s) {
    return UmlUtils.getUmlResource(s.modelSet);
  }

  /** The resource holding the container of r's first root (r is a controlled fragment of it), else null. */
  static Resource controlledFrom(Resource r) {
    for (EObject root : r.getContents()) {
      EObject c = root.eContainer();
      if (c != null && c.eResource() != null && c.eResource() != r) {
        return c.eResource();
      }
    }
    return null;
  }

  /** Whether r is the main .uml or a (transitive) fragment of it. */
  private static boolean inModel(Resource r, Resource main) {
    for (int i = 0; r != null && i < 50; i++) {
      if (r == main) {
        return true;
      }
      r = controlledFrom(r);
    }
    return false;
  }

  static String kind(ModelService.Session s, Resource r, Resource main) {
    URI u = r.getURI();
    String ext = u.fileExtension();
    if ("notation".equals(ext) || "di".equals(ext) || "sash".equals(ext) || "aird".equals(ext)) {
      return "diagrams";
    }
    if (r == main) {
      return "model";
    }
    if (controlledFrom(r) != null && inModel(r, main)) {
      return "fragment";
    }
    boolean profile = !r.getContents().isEmpty() && r.getContents().get(0) instanceof Profile;
    if (profile) {
      return "profile";
    }
    return u.isPlatformResource() ? "import" : "library";
  }

  /** Load what the model's packages point to (applied profiles, imported packages), so they are listed. */
  private static void resolveImports(ModelService.Session s) {
    List<Resource> own = new ArrayList<>();
    Resource main = main(s);
    for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
      if (inModel(r, main)) {
        own.add(r);
      }
    }
    for (Resource r : own) {
      r.getAllContents().forEachRemaining(o -> {
        if (o instanceof ProfileApplication) {
          ((ProfileApplication) o).getAppliedProfile();
        } else if (o instanceof PackageImport) {
          ((PackageImport) o).getImportedPackage();
        }
      });
    }
  }

  /**
   * Whether a .notation holds diagrams of this model (of its .uml or a fragment), not of an imported model that
   * Papyrus loaded along with it.
   */
  static boolean ownDiagrams(ModelService.Session s, Resource notation) {
    Resource uml = umlOf(s, notation);
    return uml == null || inModel(uml, main(s));
  }

  /** The .uml a .notation/.di belongs to (same name), if it is loaded. */
  private static Resource umlOf(ModelService.Session s, Resource r) {
    URI uml = r.getURI().trimFileExtension().appendFileExtension("uml");
    return s.modelSet.getResource(uml, false);
  }

  private static final List<String> ORDER = List.of("model", "fragment", "import", "profile", "library", "diagrams");

  /** /resources: {model, resources:[{uri, path, kind, readOnly, dirty, roots, rootCount, parent?}]}. */
  static Object resources(String di) {
    ModelService.Session s = ModelService.session(di);
    resolveImports(s);
    Resource main = main(s);
    List<Map<String, Object>> out = new ArrayList<>();
    for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
      if (!r.isLoaded() || r.getContents().isEmpty()) {
        continue;
      }
      URI u = r.getURI();
      if (!u.isPlatformResource() && !u.isPlatformPlugin() && !"pathmap".equals(u.scheme())) {
        continue; // metamodels registered by namespace URI and the like: tool infrastructure, not the model
      }
      if (u.isPlatformPlugin() && !"uml".equals(u.fileExtension())) {
        continue; // tool configuration loaded into the model set (Sirius property descriptions, ...)
      }
      String kind = kind(s, r, main);
      Resource owner = "diagrams".equals(kind) ? umlOf(s, r) : null;
      if (owner != null && !owner.getURI().isPlatformResource()) {
        continue; // the diagrams of a profile or library: part of that profile or library, not of this model
      }
      Map<String, Object> m = new LinkedHashMap<>();
      m.put("uri", u.toString());
      m.put("path", u.isPlatformResource() ? u.toPlatformString(true) : null);
      m.put("name", u.lastSegment() == null ? u.toString() : URI.decode(u.lastSegment()));
      m.put("kind", kind);
      // the diagrams of an imported model are part of that import: as read-only as its .uml
      m.put("readOnly", readOnly(s, r) || owner != null && !inModel(owner, main) && readOnly(s, owner));
      m.put("dirty", r.isModified());
      List<Object> roots = new ArrayList<>();
      int count = 0;
      for (EObject o : r.getContents()) {
        if (!(o instanceof Element) && !(o instanceof Diagram)) {
          continue; // stereotype applications (roots of the .uml), the .di's sash model
        }
        if (count++ < MAX_ROOTS) {
          roots.add(ModelService.ref(s, o));
        }
      }
      m.put("roots", roots);
      m.put("rootCount", count);
      Resource parent = null;
      if ("fragment".equals(kind) || "import".equals(kind)) {
        parent = controlledFrom(r);
      } else if ("diagrams".equals(kind)) {
        parent = owner;
      }
      if (parent != null) {
        m.put("parent", parent.getURI().toString());
      }
      if (r.getContents().get(0) instanceof Package && !(r.getContents().get(0) instanceof Profile)
          && "library".equals(kind)) {
        m.put("library", ((Package) r.getContents().get(0)).getName());
      }
      out.add(m);
    }
    Map<String, Integer> rank = new HashMap<>();
    for (int i = 0; i < ORDER.size(); i++) {
      rank.put(ORDER.get(i), i);
    }
    out.sort((a, b) -> {
      int c = Integer.compare(rank.getOrDefault(a.get("kind"), 9), rank.getOrDefault(b.get("kind"), 9));
      return c != 0 ? c : String.valueOf(a.get("uri")).compareTo(String.valueOf(b.get("uri")));
    });
    return Json.obj("model", di, "resources", out);
  }

  /**
   * Root rows for the tree: the roots of the given resources (csv of URIs, or "all" = every import, profile and
   * library), each as the top of its containment (a fragment's model root), each once.
   */
  static List<Map<String, Object>> externalRoots(ModelService.Session s, String which) {
    List<Map<String, Object>> out = new ArrayList<>();
    if (which == null || which.isEmpty()) {
      return out;
    }
    Resource main = main(s);
    List<String> wanted = "all".equals(which) ? null : List.of(which.split(","));
    java.util.Set<EObject> seen = new java.util.HashSet<>();
    for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
      if (!r.isLoaded()) {
        continue;
      }
      String k = kind(s, r, main);
      if (!("import".equals(k) || "profile".equals(k) || "library".equals(k))) {
        continue;
      }
      if (wanted != null && !wanted.contains(r.getURI().toString())) {
        continue;
      }
      for (EObject o : r.getContents()) {
        // a fragment of an imported model shows under its model's root (so a tree path from the top works)
        EObject top = org.eclipse.emf.ecore.util.EcoreUtil.getRootContainer(o);
        if (top instanceof Element && seen.add(top) && top.eResource() != main) {
          out.add(ModelService.item(s, top));
        }
      }
    }
    return out;
  }
}
