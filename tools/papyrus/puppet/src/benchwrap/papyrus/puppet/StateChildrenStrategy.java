// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.List;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.uml.diagram.statemachine.custom.strategies.StateSemanticConnectionsStrategy;
import org.eclipse.uml2.uml.Region;

/**
 * Canonical children of a State shape without its Regions (plugin.xml, ahead of Papyrus' own strategy for
 * StateEditPart). GMF's drop policy turns canonical mode back on after a drop, and Papyrus' canonical edit policy then
 * syncs the State's semantic children into the State view; Papyrus' {@link StateSemanticConnectionsStrategy} lists
 * every owned element, Regions included, so each Region got a second view directly under the State_Shape, outside
 * its State_RegionCompartment (where the drop had already made the real one): zero size at (-10,-10), invisible, and
 * re-created at once when deleted. Anything dropped "into the region" by element id could land in it and vanish.
 * Regions belong to the region compartment, whose own canonical sync keeps handling them; entry/exit/do behaviour
 * labels and internal transitions stay with the State.
 */
public class StateChildrenStrategy extends StateSemanticConnectionsStrategy {

  @Override
  public List<? extends EObject> getCanonicalSemanticChildren(EObject semanticFromEditPart, View viewFromEditPart) {
    List<EObject> out = new ArrayList<>(super.getCanonicalSemanticChildren(semanticFromEditPart, viewFromEditPart));
    out.removeIf(o -> o instanceof Region);
    return out;
  }
}
