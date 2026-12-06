// SPDX-FileCopyrightText: Copyright DB InfraGO AG and contributors
// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0
//
// Adapted from DB InfraGO's EULYNX Papyrus plugin (https://github.com/dbinfrago/eulynx-papyrus-plugin,
// src/com/eulynx/papyrus/specification/statemachine/width/WidthAwareTransitionGuardEditPart.java; Apache-2.0): the
// label width read from the label view's annotation and applied in setLabelTextHelper. Changed by vikworks: one file
// in the puppet's package with its edit part provider; the label redrawn when the annotation changes; the line breaks
// made by ColouredLabel (coloured runs, its own break rules) instead of newlines inserted into the text.

package benchwrap.papyrus.puppet;

import org.eclipse.draw2d.IFigure;
import org.eclipse.emf.common.notify.Notification;
import org.eclipse.emf.ecore.EAnnotation;
import org.eclipse.emf.ecore.EcorePackage;
import org.eclipse.gmf.runtime.diagram.ui.services.editpart.AbstractEditPartProvider;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.uml.diagram.statemachine.custom.edit.part.CustomTransitionGuardEditPart;
import org.eclipse.papyrus.uml.diagram.statemachine.edit.parts.TransitionGuardEditPart;

/**
 * A transition's trigger/guard/effect label that wraps to a width stored on its view, the way DB InfraGO's EULYNX
 * Papyrus plugin does it ("Set Label Width…", {@code com.eulynx.papyrus.specification.statemachine.width}, Apache-2.0):
 * the width is an {@link EAnnotation} on the label view (same source and key as theirs, so a model laid out here wraps
 * the same in a desktop Papyrus with that plugin), and only the displayed text gets line breaks, at token boundaries
 * (see {@link ColouredLabel}); the guard text is never changed. The label is a {@link ColouredLabel}: the trigger,
 * guard and effect are painted in the EULYNX colours, with the names their {@link TextReferences} mark.
 *
 * Papyrus places transition labels with a non-resizable locator (size = preferred size, notation {@code Location}
 * only), so a label width in the notation would be ignored; this edit part is what makes the width visible.
 * Registered through {@link Provider} (plugin.xml, priority Highest) for {@code Transition_GuardLabel} views.
 */
public class WrapGuardLabelEditPart extends CustomTransitionGuardEditPart {

  /** EAnnotation source of the wrap width: the EULYNX plugin's, for models that go back and forth. */
  public static final String SOURCE = "com.eulynx.papyrus.statemachine.labels.labelWidth";
  /** EAnnotation detail key: the width in pixels, a plain integer. */
  public static final String KEY = "width";

  public WrapGuardLabelEditPart(View view) {
    super(view);
  }

  /** Label view types whose edit part wraps to the stored width: this one and the sequence messages' names. */
  static final java.util.Set<String> WRAPPABLE = java.util.Set.of(TransitionGuardEditPart.VISUAL_ID,
      "Message_SynchNameLabel", "Message_AsynchNameLabel", "Message_ReplyNameLabel", "Message_CreateNameLabel",
      "Message_DeleteNameLabel", "Message_LostNameLabel", "Message_FoundNameLabel");

  /** Does /layout take a wrap width ({@code w}) for this label view (shown by this class or {@link SequenceLabels})? */
  static boolean wrappable(View v) {
    if (!WRAPPABLE.contains(v.getType())) {
      return false;
    }
    return TransitionGuardEditPart.VISUAL_ID.equals(v.getType())
        || v.getDiagram() != null && SequenceLabels.SEQUENCE_DIAGRAM.equals(v.getDiagram().getType());
  }

  /** The wrap width stored on a label view, or -1. */
  public static int width(View v) {
    EAnnotation a = v == null ? null : v.getEAnnotation(SOURCE);
    String s = a == null ? null : a.getDetails().get(KEY);
    if (s == null) {
      return -1;
    }
    try {
      return Integer.parseInt(s.trim());
    } catch (NumberFormatException e) {
      return -1;
    }
  }

  /** A {@link ColouredLabel}: coloured runs, wrapped at the stored width. */
  @Override
  protected IFigure createFigurePrim() {
    return new ColouredLabel();
  }

  @Override
  protected void setLabelTextHelper(IFigure figure, String text) {
    if (figure instanceof ColouredLabel) {
      ((ColouredLabel) figure).setWrapWidth(width((View) getModel()));
      ((ColouredLabel) figure).setReferences(TextReferences.names(resolveSemanticElement()));
    }
    super.setLabelTextHelper(figure, text);
  }

  /** The width annotation is replaced as a whole (see LayoutOps), so its changes arrive here as eAnnotations events. */
  @Override
  protected void handleNotificationEvent(Notification n) {
    super.handleNotificationEvent(n);
    if (n.getFeature() == EcorePackage.Literals.EMODEL_ELEMENT__EANNOTATIONS) {
      refreshLabel();
    }
  }

  /** Supplies {@link WrapGuardLabelEditPart} for {@code Transition_GuardLabel} views (plugin.xml). */
  public static class Provider extends AbstractEditPartProvider {
    @Override
    @SuppressWarnings("rawtypes")
    protected Class getNodeEditPartClass(View view) {
      return TransitionGuardEditPart.VISUAL_ID.equals(view.getType()) ? WrapGuardLabelEditPart.class : null;
    }
  }
}
