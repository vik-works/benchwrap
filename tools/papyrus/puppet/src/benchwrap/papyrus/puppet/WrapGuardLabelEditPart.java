// SPDX-FileCopyrightText: Copyright DB InfraGO AG and contributors
// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0
//
// Adapted from DB InfraGO's EULYNX Papyrus plugin (https://github.com/dbinfrago/eulynx-papyrus-plugin,
// src/com/eulynx/papyrus/specification/statemachine/width/WidthAwareTransitionGuardEditPart.java; Apache-2.0): the
// label width read from the label view's annotation, and the displayed text wrapped at token boundaries (wrap,
// wrapParagraph). Changed by vikworks: one file in the puppet's package with its edit part provider; the label redrawn
// when the annotation changes.

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.eclipse.draw2d.FigureUtilities;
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
 * the same in a desktop Papyrus with that plugin), and only the displayed string gets line breaks, at token boundaries
 * (whitespace, {@code && || == != := <= >=}, single brackets, dots and commas); the guard text is never changed.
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

  private static final Pattern TOKEN = Pattern.compile("\\s+|&&|\\|\\||==|!=|:=|<=|>=|[().,]|[^\\s().,&|=!]+|.");

  public WrapGuardLabelEditPart(View view) {
    super(view);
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

  @Override
  protected void setLabelTextHelper(IFigure figure, String text) {
    int w = width((View) getModel());
    super.setLabelTextHelper(figure, w <= 0 || text == null || text.isEmpty() ? text : wrap(text, w, figure));
  }

  /** The width annotation is replaced as a whole (see LayoutOps), so its changes arrive here as eAnnotations events. */
  @Override
  protected void handleNotificationEvent(Notification n) {
    super.handleNotificationEvent(n);
    if (n.getFeature() == EcorePackage.Literals.EMODEL_ELEMENT__EANNOTATIONS) {
      refreshLabel();
    }
  }

  static String wrap(String text, int maxWidth, IFigure figure) {
    StringBuilder out = new StringBuilder();
    String[] paragraphs = text.split("\n", -1);
    for (int i = 0; i < paragraphs.length; i++) {
      if (i > 0) {
        out.append('\n');
      }
      out.append(wrapParagraph(paragraphs[i], maxWidth, figure));
    }
    return out.toString();
  }

  private static String wrapParagraph(String p, int maxWidth, IFigure figure) {
    List<String> tokens = new ArrayList<>();
    Matcher m = TOKEN.matcher(p);
    while (m.find()) {
      tokens.add(m.group());
    }
    StringBuilder out = new StringBuilder();
    StringBuilder line = new StringBuilder();
    for (String t : tokens) {
      boolean blank = t.isBlank();
      if (line.length() == 0 && blank) {
        continue; // never start a line with whitespace
      }
      String candidate = line + t;
      if (line.length() > 0 && !blank && FigureUtilities.getTextWidth(candidate, figure.getFont()) > maxWidth) {
        append(out, line.toString());
        line = new StringBuilder(t);
      } else {
        line.append(t);
      }
    }
    append(out, line.toString());
    return out.toString();
  }

  private static void append(StringBuilder out, String line) {
    if (out.length() > 0) {
      out.append('\n');
    }
    out.append(line.stripTrailing());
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
