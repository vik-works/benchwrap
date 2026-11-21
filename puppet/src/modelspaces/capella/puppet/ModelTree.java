// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.List;
import java.util.Map;

import org.eclipse.core.resources.IFile;
import org.eclipse.core.resources.IProject;
import org.eclipse.core.resources.IWorkspaceRoot;
import org.eclipse.core.resources.ResourcesPlugin;
import org.eclipse.core.runtime.IPath;

import org.eclipse.emf.ecore.EAttribute;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.sirius.business.api.dialect.DialectManager;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.ChangeFeed;

/**
 * Lazy model browsing for a UI over models with millions of objects: one request per drill-down step, paginated,
 * O(1) id lookup through the resources' XMI id maps. Representations hang under their target element, like Capella's
 * project explorer.
 */
final class ModelTree {

  private static final int MAX_REF_TARGETS = 50;
  private static final int MAX_VALUE = 2000;

  private ModelTree() {
  }

  static EObject find(Session s, String id) {
    for (Resource r : s.getSemanticResources()) {
      EObject o = r.getEObject(id);
      if (o != null) {
        return o;
      }
    }
    for (Resource r : s.getSessionResource().getResourceSet().getResources()) { // fragments, libraries
      EObject o = r.getEObject(id);
      if (o != null) {
        return o;
      }
    }
    throw new IllegalArgumentException("no object " + id);
  }

  static Map<String, Object> ref(EObject o) {
    return Json.obj("id", EcoreUtil.getID(o), "name", DiagramOps.semanticName(o), "type", o.eClass().getName(), "icon",
        Icons.key(o));
  }

  @SuppressWarnings("unchecked")
  static Object object(String aird, String id, String filters) {
    Session s = ModelService.session(aird);
    EObject o = find(s, id);
    List<Object> path = new ArrayList<>();
    for (EObject p = o; p != null; p = p.eContainer()) {
      path.add(0, ref(p));
    }
    List<Object> attributes = new ArrayList<>();
    for (EAttribute a : o.eClass().getEAllAttributes()) {
      if (a.isDerived() && !"name".equals(a.getName())) {
        continue;
      }
      Object v = o.eGet(a);
      if (a.isMany()) {
        v = String.valueOf(v);
      }
      String sv = v == null ? null : String.valueOf(v);
      boolean richText = sv != null && (sv.startsWith("<") || "description".equals(a.getName()));
      if (sv != null && !richText && sv.length() > MAX_VALUE) {
        sv = sv.substring(0, MAX_VALUE) + "…";
      }
      Map<String, Object> am = Json.obj("name", a.getName(), "value", sv, "type", a.getEAttributeType().getName(),
          "kind", PropertyOps.kind(a), "editable", PropertyOps.editable(s, o, a));
      if (a.getEAttributeType() instanceof org.eclipse.emf.ecore.EEnum) {
        List<String> lits = new ArrayList<>();
        for (org.eclipse.emf.ecore.EEnumLiteral l : ((org.eclipse.emf.ecore.EEnum) a.getEAttributeType()).getELiterals()) {
          lits.add(l.getName());
        }
        am.put("literals", lits);
      }
      attributes.add(am);
    }
    List<Object> references = new ArrayList<>();
    for (EReference r : o.eClass().getEAllReferences()) {
      if (r.isContainment() || r.isContainer() || r.isTransient() && !r.isDerived()) {
        continue;
      }
      Object v;
      try {
        v = o.eGet(r, true);
      } catch (RuntimeException e) { // some derived Capella features need context; skip
        continue;
      }
      List<Object> targets = new ArrayList<>();
      int count = 0;
      if (r.isMany()) {
        for (Object t : (Collection<Object>) v) {
          if (t instanceof EObject) {
            if (count < MAX_REF_TARGETS) {
              targets.add(ref((EObject) t));
            }
            count++;
          }
        }
      } else if (v instanceof EObject) {
        targets.add(ref((EObject) v));
        count = 1;
      }
      if (count > 0) {
        references.add(Json.obj("name", r.getName(), "derived", r.isDerived(), "many", r.isMany(), "count", count,
            "targets", targets));
      }
    }
    List<Object> reps = new ArrayList<>();
    for (DRepresentationDescriptor d : DialectManager.INSTANCE.getRepresentationDescriptors(o, s)) {
      reps.add(Json.obj("id", d.getUid(), "name", d.getName(), "type",
          d.getDescription() == null ? null : d.getDescription().getName(), "icon", Icons.key(d)));
    }
    // rich text: resolve every hlink:// in HTML attributes now, so the client renders links without extra requests
    Map<String, Object> links = new LinkedHashMap<>();
    for (EAttribute a : o.eClass().getEAllAttributes()) {
      Object v = a.isMany() ? null : o.eGet(a);
      if (v instanceof String && ((String) v).contains("hlink://")) {
        Matcher m = HLINK.matcher((String) v);
        while (m.find()) {
          links.computeIfAbsent(m.group(1), k -> resolveLink(s, k));
        }
      }
    }
    EStructuralFeature f = o.eContainingFeature();
    return Json.obj("id", id, "version", ChangeFeed.version(id), "name", DiagramOps.semanticName(o), "type",
        o.eClass().getName(), "icon", Icons.key(o),
        "package",
        o.eClass().getEPackage().getName(), "containingFeature", f == null ? null : f.getName(), "path", path,
        "attributes", attributes, "references", references, "representations", reps, "links", links, "treePath", Explorer.treePath(aird, o, filters), "childCount",
        o.eContents().size(), "resource", Explorer.resource(o), "readOnly", ResourceOps.readOnly(s, o));
  }

  /** Capella rich-text links: {@code <a href="hlink://<id>">}, id = semantic element, representation descriptor or
   * representation (DDiagram) uid, sometimes with a trailing slash. */
  private static final Pattern HLINK = Pattern.compile("hlink://([^\"'/&<>\\s]+)");

  static Map<String, Object> resolveLink(Session s, String id) {
    for (DRepresentationDescriptor d : DialectManager.INSTANCE.getAllRepresentationDescriptors(s)) {
      String repUid = d.getRepPath() == null || d.getRepPath().getResourceURI() == null ? null
          : d.getRepPath().getResourceURI().fragment();
      if (id.equals(d.getUid()) || id.equals(repUid)) {
        return Json.obj("kind", "representation", "id", d.getUid(), "name", d.getName(), "type",
            d.getDescription() == null ? null : d.getDescription().getName(), "icon", Icons.key(d));
      }
    }
    try {
      EObject t = find(s, id);
      return Json.obj("kind", "object", "id", EcoreUtil.getID(t), "name", DiagramOps.semanticName(t), "type",
          t.eClass().getName(), "icon", Icons.key(t));
    } catch (IllegalArgumentException e) {
      return Json.obj("kind", "missing", "id", id);
    }
  }

  private static final Map<String, String> IMAGE_TYPES = Map.of("png", "image/png", "jpg", "image/jpeg", "jpeg",
      "image/jpeg", "gif", "image/gif", "svg", "image/svg+xml", "bmp", "image/bmp", "webp", "image/webp");

  /**
   * Serve an image referenced from rich text. Capella stores workspace-relative paths ("<project>/images/x.png");
   * if the project was renamed/imported under another name, fall back to the model's own project. Images only, open
   * projects only, no "..".
   *
   * @return { content type, bytes }
   */
  static Object[] file(String aird, String path) throws java.io.IOException {
    ModelService.session(aird); // model must be open
    IPath p = new org.eclipse.core.runtime.Path(path);
    String ext = p.getFileExtension() == null ? "" : p.getFileExtension().toLowerCase(Locale.ROOT);
    String type = IMAGE_TYPES.get(ext);
    if (type == null || path.contains("..") || p.segmentCount() < 2) {
      throw new IllegalArgumentException("not a project image: " + path);
    }
    IWorkspaceRoot root = ResourcesPlugin.getWorkspace().getRoot();
    IFile f = root.getFile(p.makeRelative());
    if (!f.exists()) {
      IProject own = root.getFile(new org.eclipse.core.runtime.Path(aird)).getProject();
      f = own.getFile(p.makeRelative().removeFirstSegments(1));
    }
    if (!f.exists() || !f.getProject().isOpen() || f.getLocation() == null) {
      throw new IllegalArgumentException("no such file: " + path);
    }
    return new Object[] { type, java.nio.file.Files.readAllBytes(f.getLocation().toFile().toPath()) };
  }
}
