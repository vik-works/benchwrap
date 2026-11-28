// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import org.eclipse.emf.ecore.EClass;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;

/**
 * Find model elements by name (and type): what a person types into a search box, and what an assistant needs before it
 * can refer to anything. Exact names rank first, then prefixes, then substrings; shorter paths win ties. The tool says
 * where to look, what counts as a match for a type, and what a result row shows ({@link Scope}).
 */
public final class Search {

  /** The tool's side of a search. */
  public interface Scope {
    /** The resources to scan, in order. */
    Iterable<Resource> resources();

    /** Skip this object and everything it contains (not counted as scanned). */
    default boolean prune(EObject o) {
      return false;
    }

    /** Whether o is of the given type (by name). */
    boolean isA(EObject o, String type);

    /** The name matched against the query; null or empty: never a hit. */
    String name(EObject o);

    /** The id of a hit; null: never a hit. */
    String id(EObject o);

    /** One result row. */
    Map<String, Object> row(EObject o);
  }

  private Search() {
  }

  private static final class Hit { // a class, not a record: Capella 5.1 runs Java 14
    private final int rank;
    private final int depth;
    private final EObject o;

    Hit(int rank, int depth, EObject o) {
      this.rank = rank;
      this.depth = depth;
      this.o = o;
    }

    int rank() {
      return rank;
    }

    int depth() {
      return depth;
    }

    EObject o() {
      return o;
    }
  }

  /** {@code GET /search}: {query, type, total, scanned, results}. UI thread. */
  public static Object search(Scope scope, String query, String type, int limit) {
    String q = query == null ? "" : query.trim().toLowerCase(Locale.ROOT);
    String t = type == null || type.isBlank() ? null : type.trim();
    List<Hit> hits = new ArrayList<>();
    int scanned = 0;
    for (Resource r : scope.resources()) {
      for (var it = r.getAllContents(); it.hasNext();) {
        EObject o = it.next();
        if (scope.prune(o)) {
          it.prune();
          continue;
        }
        scanned++;
        if (t != null && !scope.isA(o, t)) {
          continue;
        }
        String name = scope.name(o);
        if (name == null || name.isEmpty()) {
          continue;
        }
        String n = name.toLowerCase(Locale.ROOT);
        int rank = q.isEmpty() ? 3 : n.equals(q) ? 0 : n.startsWith(q) ? 1 : n.contains(q) ? 2 : -1;
        if (rank >= 0 && scope.id(o) != null) {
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
      out.add(scope.row(h.o()));
    }
    return Json.obj("query", query, "type", t, "total", hits.size(), "scanned", scanned, "results", out);
  }

  /** The class itself or any supertype, by name: "AbstractFunction" finds system, logical and physical functions. */
  public static boolean isA(EClass c, String type) {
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
