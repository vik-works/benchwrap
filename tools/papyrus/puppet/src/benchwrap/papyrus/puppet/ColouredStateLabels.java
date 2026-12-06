// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import org.eclipse.draw2d.IFigure;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.gmf.runtime.diagram.ui.services.editpart.AbstractEditPartProvider;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.uml.diagram.statemachine.custom.edit.part.CustomDoActivityStateBehaviorStateEditPart;
import org.eclipse.papyrus.uml.diagram.statemachine.custom.edit.part.CustomEntryStateBehaviorEditPart;
import org.eclipse.papyrus.uml.diagram.statemachine.custom.edit.part.CustomExitStateBehaviorEditPart;
import org.eclipse.papyrus.uml.diagram.statemachine.edit.parts.DoActivityStateBehaviorStateEditPart;
import org.eclipse.papyrus.uml.diagram.statemachine.edit.parts.EntryStateBehaviorEditPart;
import org.eclipse.papyrus.uml.diagram.statemachine.edit.parts.ExitStateBehaviorEditPart;
import org.eclipse.papyrus.uml.diagram.statemachine.edit.parts.InternalTransitionEditPart;

/**
 * The texts inside a State shape painted as {@link ColouredLabel}s (centred, as Papyrus' {@code CenteredWrappedLabel}
 * that they replace): the entry, exit and do behaviours ({@code Behavior_EntryBehaviorLabel},
 * {@code Behavior_ExitBehaviorLabel}, {@code Behavior_DoActivityBehaviorLabel}) and the internal transitions
 * ({@code Transition_InternalTransitionLabel}). Each subclasses the edit part Papyrus would use, only the figure and
 * the references differ. Registered through {@link Provider} (plugin.xml, priority Highest).
 */
public final class ColouredStateLabels {

  private ColouredStateLabels() {
  }

  static void apply(IFigure figure, EObject element) {
    if (figure instanceof ColouredLabel) {
      ((ColouredLabel) figure).setReferences(TextReferences.names(element));
    }
  }

  /** An entry behaviour. */
  public static class Entry extends CustomEntryStateBehaviorEditPart {
    public Entry(View view) {
      super(view);
    }

    @Override
    protected IFigure createFigurePrim() {
      return ColouredLabel.centred();
    }

    @Override
    protected void setLabelTextHelper(IFigure figure, String text) {
      apply(figure, resolveSemanticElement());
      super.setLabelTextHelper(figure, text);
    }
  }

  /** An exit behaviour. */
  public static class Exit extends CustomExitStateBehaviorEditPart {
    public Exit(View view) {
      super(view);
    }

    @Override
    protected IFigure createFigurePrim() {
      return ColouredLabel.centred();
    }

    @Override
    protected void setLabelTextHelper(IFigure figure, String text) {
      apply(figure, resolveSemanticElement());
      super.setLabelTextHelper(figure, text);
    }
  }

  /** A do activity. */
  public static class DoActivity extends CustomDoActivityStateBehaviorStateEditPart {
    public DoActivity(View view) {
      super(view);
    }

    @Override
    protected IFigure createFigurePrim() {
      return ColouredLabel.centred();
    }

    @Override
    protected void setLabelTextHelper(IFigure figure, String text) {
      apply(figure, resolveSemanticElement());
      super.setLabelTextHelper(figure, text);
    }
  }

  /** An internal transition (trigger, guard and effect in one line, as on an edge). */
  public static class Internal extends InternalTransitionEditPart {
    public Internal(View view) {
      super(view);
    }

    @Override
    protected IFigure createFigurePrim() {
      return ColouredLabel.centred();
    }

    @Override
    protected void setLabelTextHelper(IFigure figure, String text) {
      apply(figure, resolveSemanticElement());
      super.setLabelTextHelper(figure, text);
    }
  }

  /** Supplies the classes above for their view types (plugin.xml). */
  public static class Provider extends AbstractEditPartProvider {
    @Override
    @SuppressWarnings("rawtypes")
    protected Class getNodeEditPartClass(View view) {
      switch (view.getType()) {
      case EntryStateBehaviorEditPart.VISUAL_ID:
        return Entry.class;
      case ExitStateBehaviorEditPart.VISUAL_ID:
        return Exit.class;
      case DoActivityStateBehaviorStateEditPart.VISUAL_ID:
        return DoActivity.class;
      case InternalTransitionEditPart.VISUAL_ID:
        return Internal.class;
      default:
        return null;
      }
    }
  }
}
