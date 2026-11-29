// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.List;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.papyrus.infra.architecture.ArchitectureDomainManager;
import org.eclipse.papyrus.infra.core.architecture.RepresentationKind;
import org.eclipse.papyrus.infra.gmfdiag.representation.PapyrusDiagram;
import org.eclipse.papyrus.infra.viewpoints.policy.PolicyChecker;
import org.eclipse.papyrus.infra.viewpoints.policy.ViewPrototype;

import benchwrap.puppet.core.Json;

/**
 * Diagram kinds that can be created on an element: the architecture framework's view prototypes for it (what
 * Papyrus' "New Diagram" menu offers), GMF diagrams only (Papyrus' Sirius diagrams and tables are left out).
 */
final class KindOps {

  private KindOps() {
  }

  /** /diagramKinds?id → {id, kinds:[{name, label, diagram:true, id, icon}]}; name and id both work for /createDiagram. */
  static Object kinds(String di, String id) {
    ModelService.Session s = ModelService.session(di);
    EObject o = ModelService.find(s, id);
    List<Object> out = new ArrayList<>();
    for (ViewPrototype p : PolicyChecker.getFor(o).getPrototypesFor(o)) {
      RepresentationKind k = p.getRepresentationKind();
      if (!(k instanceof PapyrusDiagram)) {
        continue;
      }
      out.add(Json.obj("name", k.getName(), "label", p.getLabel(), "diagram", true, "id", k.getId(), "icon",
          Icons.keyOfUri(k, k.getIcon())));
    }
    return Json.obj("id", id, "kinds", out);
  }

  /** A kind given by id, name or label → its id. */
  static String resolve(String kind) {
    ArchitectureDomainManager m = ArchitectureDomainManager.getInstance();
    if (m.getRepresentationKindById(kind) != null) {
      return kind;
    }
    for (var ctx : m.getVisibleArchitectureContexts()) {
      for (var vp : ctx.getViewpoints()) {
        for (RepresentationKind k : vp.getRepresentationKinds()) {
          if (k instanceof PapyrusDiagram && (kind.equals(k.getName()) || kind.equalsIgnoreCase(
              ModelService.shortKind(k.getId(), null)))) {
            return k.getId();
          }
        }
      }
    }
    throw new IllegalArgumentException("unknown diagram kind " + kind);
  }
}
