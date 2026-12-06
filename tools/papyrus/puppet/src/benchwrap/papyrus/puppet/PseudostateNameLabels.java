// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import org.eclipse.draw2d.IFigure;
import org.eclipse.gef.EditPart;
import org.eclipse.gef.GraphicalEditPart;
import org.eclipse.gmf.runtime.common.core.service.AbstractProvider;
import org.eclipse.gmf.runtime.common.core.service.IOperation;
import org.eclipse.gmf.runtime.diagram.ui.services.editpolicy.CreateEditPoliciesOperation;
import org.eclipse.gmf.runtime.diagram.ui.services.editpolicy.IEditPolicyProvider;
import org.eclipse.gmf.runtime.draw2d.ui.figures.WrappingLabel;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.infra.gmfdiag.common.editpolicies.IndirectMaskLabelEditPolicy;
import org.eclipse.papyrus.uml.diagram.common.editpolicies.MaskManagedFloatingLabelEditPolicy;

/**
 * Pseudostate names without the leading blank Papyrus puts in front of them. A floating name label's text comes from
 * {@code FloatingLabelHelper.getCustomLabel} (uml.diagram.common, through {@link MaskManagedFloatingLabelEditPolicy}),
 * which appends {@code " " + name} for the name part of the mask, also when nothing precedes it: the label reads
 * {@code " Initial0"}, and its text starts one blank right of the label's left edge (Batik keeps the blank in the
 * SVG: {@code xml:space="preserve"}). This provider (plugin.xml) replaces that edit policy on the
 * {@code Pseudostate_*FloatingNameLabel} edit parts by one that drops a single leading blank after Papyrus has set the
 * text; the name itself, the parser (direct edit) and the label's position are untouched.
 */
public class PseudostateNameLabels extends AbstractProvider implements IEditPolicyProvider {

  static boolean isPseudostateName(EditPart ep) {
    Object m = ep == null ? null : ep.getModel();
    String t = m instanceof View ? ((View) m).getType() : null;
    return t != null && t.startsWith("Pseudostate_") && t.endsWith("FloatingNameLabel");
  }

  @Override
  public boolean provides(IOperation operation) {
    return operation instanceof CreateEditPoliciesOperation
        && isPseudostateName(((CreateEditPoliciesOperation) operation).getEditPart());
  }

  @Override
  public void createEditPolicies(EditPart editPart) {
    if (isPseudostateName(editPart)) {
      editPart.installEditPolicy(IndirectMaskLabelEditPolicy.INDRIRECT_MASK_MANAGED_LABEL, new Trimmed());
    }
  }

  /** Papyrus' floating label policy, without the separator blank in front of the name. */
  static class Trimmed extends MaskManagedFloatingLabelEditPolicy {
    @Override
    public void refreshDisplay() {
      super.refreshDisplay();
      if (getHost() instanceof GraphicalEditPart) {
        IFigure f = ((GraphicalEditPart) getHost()).getFigure();
        if (f instanceof WrappingLabel) {
          String s = ((WrappingLabel) f).getText();
          if (s != null && s.startsWith(" ")) {
            ((WrappingLabel) f).setText(s.substring(1));
          }
        }
      }
    }
  }
}
