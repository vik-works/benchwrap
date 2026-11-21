// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;

import org.eclipse.emf.ecore.EClass;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.sirius.business.api.session.Session;

/**
 * Find model elements by name (and type): what a person types into a search box, and what an assistant needs before it
 * can refer to anything. Exact names rank first, then prefixes, then substrings; shorter paths win ties.
 */
final class SearchOps {

  private SearchOps() {
  }

  private record Hit(int rank, int depth, EObject o) {
  }

  static Object search(String aird, String query, String type, int limit) {
    Session s = ModelService.session(aird);
    String q = query == null ? "" : query.trim().toLowerCase(Locale.ROOT);
    String t = type == null || type.isBlank() ? null : type.trim();
    List<Hit> hits = new ArrayList<>();
    int scanned = 0;
    for (Resource r : s.getSemanticResources()) {
      for (var it = r.getAllContents(); it.hasNext();) {
        EObject o = it.next();
        scanned++;
        if (t != null && !isA(o.eClass(), t)) {
          continue;
        }
        String name = ScenarioOps.name(o);
        if (name == null || name.isEmpty()) {
          continue;
        }
        String n = name.toLowerCase(Locale.ROOT);
        int rank = q.isEmpty() ? 3 : n.equals(q) ? 0 : n.startsWith(q) ? 1 : n.contains(q) ? 2 : -1;
        if (rank >= 0 && EcoreUtil.getID(o) != null) {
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
      out.add(Json.obj("id", EcoreUtil.getID(o), "name", ScenarioOps.name(o), "type", o.eClass().getName(), "path",
          HomeOps.path(o), "layer", HomeOps.layerOf(o)));
    }
    return Json.obj("query", query, "type", t, "total", hits.size(), "scanned", scanned, "results", out);
  }

  /** the class itself or any supertype, by name: "AbstractFunction" finds system, logical and physical functions */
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
