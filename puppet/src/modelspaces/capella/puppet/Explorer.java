// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import org.eclipse.core.resources.IFile;
import org.eclipse.core.resources.ResourcesPlugin;
import org.eclipse.core.runtime.Path;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;
import org.polarsys.capella.core.platform.sirius.ui.navigator.viewer.CapellaNavigatorContentProvider;
import org.polarsys.capella.core.platform.sirius.ui.navigator.viewer.CapellaNavigatorLabelProvider;

import benchwrap.puppet.core.Json;

/**
 * The model tree as Capella's Project Explorer builds it: Capella's own navigator content provider for the structure
 * (Project concept hidden, Part implicit views, representations under their targets, viewpoint folders, resources)
 * and the explorer's filters on top ({@link TreeFilters}). Model elements are addressed by their id; other explorer
 * nodes (viewpoint folders, resources, ...) get a stable synthetic id {@code x:<hash of parent + label>}. UI thread.
 */
final class Explorer {

  /** Above this many children, child counts are reported unfiltered (filtering each grandchild costs too much). */
  private static final int FILTER_COUNT_LIMIT = 2000;

  private static CapellaNavigatorContentProvider cp;
  private static CapellaNavigatorLabelProvider lp;
  /** synthetic id -> explorer node (latest instance) */
  private static final Map<String, Object> synthetic = new ConcurrentHashMap<>();

  private Explorer() {
  }

  private static CapellaNavigatorContentProvider cp() {
    if (cp == null) {
      cp = new CapellaNavigatorContentProvider();
      lp = new CapellaNavigatorLabelProvider();
    }
    return cp;
  }

  static IFile airdFile(String aird) {
    return ResourcesPlugin.getWorkspace().getRoot().getFile(new Path(aird));
  }

  static Object node(Session s, String aird, String id) {
    if (id == null || id.isEmpty()) {
      return airdFile(aird);
    }
    if (id.startsWith("x:")) {
      Object o = synthetic.get(id);
      if (o == null) {
        throw new IllegalArgumentException("unknown explorer node " + id + " (puppet restarted? reload the tree)");
      }
      return o;
    }
    return ModelTree.find(s, id);
  }

  static String idOf(Object parentKey, Object o) {
    if (o instanceof DRepresentationDescriptor) {
      return ((DRepresentationDescriptor) o).getUid();
    }
    if (o instanceof EObject && EcoreUtil.getID((EObject) o) != null) {
      return EcoreUtil.getID((EObject) o);
    }
    String key = parentKey + "|" + o.getClass().getName() + "|" + text(o);
    try {
      String id = "x:" + HexFormat.of().formatHex(
          MessageDigest.getInstance("SHA-1").digest(key.getBytes(StandardCharsets.UTF_8)), 0, 8);
      synthetic.put(id, o);
      return id;
    } catch (NoSuchAlgorithmException e) {
      throw new IllegalStateException(e);
    }
  }

  static String text(Object o) {
    cp();
    try {
      return o instanceof EObject ? DiagramOps.semanticName((EObject) o) : lp.getText(o);
    } catch (RuntimeException e) {
      return String.valueOf(o);
    }
  }

  static List<Object> visibleChildren(Object parent, List<TreeFilters.F> active) {
    List<Object> out = new ArrayList<>();
    for (Object c : cp().getChildren(parent)) {
      if (TreeFilters.visible(active, parent, c)) {
        out.add(c);
      }
    }
    return out;
  }

  static Object children(String aird, String id, int offset, int limit, String filters) {
    Session s = ModelService.session(aird);
    List<TreeFilters.F> active = TreeFilters.active(filters);
    Object parent = node(s, aird, id);
    Object[] raw = cp().getChildren(parent);
    List<Object> all = visibleChildren(parent, active);
    String parentKey = id == null ? "" : id;
    List<Object> items = new ArrayList<>();
    for (int i = offset; i < Math.min(all.size(), offset + limit); i++) {
      Object c = all.get(i);
      int rawCount = cp().getChildren(c).length;
      int count = rawCount > FILTER_COUNT_LIMIT ? rawCount : visibleChildren(c, active).size();
      if (c instanceof DRepresentationDescriptor) {
        DRepresentationDescriptor d = (DRepresentationDescriptor) c;
        items.add(Json.obj("kind", "representation", "id", d.getUid(), "name", d.getName(), "type",
            d.getDescription() == null ? null : d.getDescription().getName(), "icon", Icons.key(d), "resource",
            resource(d)));
      } else if (c instanceof EObject && EcoreUtil.getID((EObject) c) != null) {
        EObject e = (EObject) c;
        items.add(Json.obj("kind", "object", "id", EcoreUtil.getID(e), "name", DiagramOps.semanticName(e), "type",
            e.eClass().getName(), "childCount", count, "icon", Icons.key(e), "resource", resource(e)));
      } else {
        items.add(Json.obj("kind", "group", "id", idOf(parentKey, c), "name", text(c), "type",
            c.getClass().getSimpleName().replace("Impl", ""), "childCount", count, "icon", Icons.key(c)));
      }
    }
    return Json.obj("parent", id, "offset", offset, "total", all.size(), "hidden", raw.length - all.size(), "items",
        items);
  }

  /** The resource an element lives in (main model, fragment, library; aird or airdfragment for descriptors). */
  static String resource(EObject o) {
    return o.eResource() == null ? null : o.eResource().getURI().toString();
  }

  /**
   * Where {@code o} sits in the explorer tree: walk its containment chain from the aird down, keeping the steps the
   * explorer shows (it skips e.g. the Project). For each kept step: which active filters hide it.
   *
   * @return {"steps": [{id, name, type, icon, hiddenBy?}], "complete": false if o itself is not reachable}
   */
  static Map<String, Object> treePath(String aird, EObject o, String filters) {
    List<TreeFilters.F> active = TreeFilters.active(filters);
    List<EObject> chain = new ArrayList<>();
    for (EObject p = o; p != null; p = p.eContainer()) {
      chain.add(0, p);
    }
    Object parent = airdFile(aird);
    List<Object> steps = new ArrayList<>();
    boolean complete = false;
    for (EObject a : chain) {
      List<Object> kids = Arrays.asList(cp().getChildren(parent));
      if (!kids.contains(a)) {
        continue; // not an explorer node (e.g. the Project when the project concept is hidden)
      }
      Map<String, Object> r = ModelTree.ref(a);
      List<String> hiddenBy = TreeFilters.hiddenBy(active, parent, a);
      if (!hiddenBy.isEmpty()) {
        r.put("hiddenBy", hiddenBy);
      }
      steps.add(r);
      parent = a;
      complete = a == o;
    }
    return Json.obj("steps", steps, "complete", complete);
  }
}
