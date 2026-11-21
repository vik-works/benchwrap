// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;

import org.eclipse.emf.ecore.EClass;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.uml2.uml.Element;
import org.eclipse.uml2.uml.Stereotype;

/**
 * Find model elements by name (and type), same ranking and result shape as the Capella puppet: exact names first,
 * then prefixes, then substrings; shorter paths win ties. {@code type} matches the metaclass or any supertype
 * ("Classifier" finds Blocks) or an applied stereotype or any of its generals ("Block", "Requirement").
 * {@code layer}: the element's top-level package below the model (Capella's layer has no UML counterpart).
 */
final class SearchOps {

  private SearchOps() {
  }

  private record Hit(int rank, int depth, EObject o) {
  }

  static Object search(String di, String query, String type, int limit) {
    ModelService.Session s = ModelService.session(di);
    String q = query == null ? "" : query.trim().toLowerCase(Locale.ROOT);
    String t = type == null || type.isBlank() ? null : type.trim();
    List<Hit> hits = new ArrayList<>();
    int scanned = 0;
    for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
      if (!r.getURI().isPlatformResource() || !"uml".equals(r.getURI().fileExtension())) {
        continue;
      }
      for (var it = r.getAllContents(); it.hasNext();) {
        EObject o = it.next();
        if (!(o instanceof Element)) {
          it.prune(); // stereotype applications, annotations' contents
          continue;
        }
        scanned++;
        if (t != null && !isA(o, t)) {
          continue;
        }
        String name = ModelService.name(o);
        if (name == null || name.isEmpty()) {
          continue;
        }
        String n = name.toLowerCase(Locale.ROOT);
        int rank = q.isEmpty() ? 3 : n.equals(q) ? 0 : n.startsWith(q) ? 1 : n.contains(q) ? 2 : -1;
        if (rank >= 0 && ModelService.id(o) != null) {
          int depth = 0;
          for (EObject c = o.eContainer(); c != null; c = c.eContainer()) {
            depth++;
          }
          hits.add(new Hit(rank, depth, o));
        }
      }
    }
    hits.sort(Comparator.comparingInt(Hit::rank).thenComparingInt(Hit::depth));
    List<Object> out = new ArrayList<>();
    for (Hit h : hits.subList(0, Math.min(limit, hits.size()))) {
      EObject o = h.o();
      out.add(Json.obj("id", ModelService.id(o), "name", ModelService.name(o), "type", ModelService.typeName(o),
          "path", path(o), "layer", layer(o), "metaclass", o.eClass().getName(), "icon", Icons.key(s, o)));
    }
    return Json.obj("query", query, "type", t, "total", hits.size(), "scanned", scanned, "results", out);
  }

  static String path(EObject o) {
    List<String> parts = new ArrayList<>();
    for (EObject c = o.eContainer(); c != null; c = c.eContainer()) {
      String n = ModelService.name(c);
      if (n != null && !n.isEmpty()) {
        parts.add(0, n);
      }
    }
    return String.join(" › ", parts);
  }

  private static String layer(EObject o) {
    EObject top = o;
    while (top.eContainer() != null && top.eContainer().eContainer() != null) {
      top = top.eContainer();
    }
    return top == o || top.eContainer() == null ? null : ModelService.name(top);
  }

  static boolean isA(EObject o, String type) {
    if (isA(o.eClass(), type)) {
      return true;
    }
    for (Stereotype st : ((Element) o).getAppliedStereotypes()) {
      if (st.getName().equalsIgnoreCase(type) || st.getQualifiedName().equalsIgnoreCase(type)) {
        return true;
      }
      for (org.eclipse.uml2.uml.Classifier g : st.allParents()) {
        if (type.equalsIgnoreCase(g.getName())) {
          return true;
        }
      }
    }
    return false;
  }

  static boolean isA(EClass c, String type) {
    if (c.getName().equalsIgnoreCase(type)) {
      return true;
    }
    for (EClass sup : c.getEAllSuperTypes()) {
      if (sup.getName().equalsIgnoreCase(type)) {
        return true;
      }
    }
    return false;
  }
}
