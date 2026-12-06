// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.lang.reflect.Field;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import org.eclipse.draw2d.Figure;
import org.eclipse.draw2d.IFigure;
import org.eclipse.gef.GraphicalEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.DiagramEditPart;
import org.eclipse.swt.graphics.Font;
import org.eclipse.swt.graphics.FontData;
import org.eclipse.swt.widgets.Display;

/**
 * Font families a model's style sheet names but the image does not have, drawn with their metric twins: the image has
 * Google's Croscore fonts (Apache-2.0) instead of Liberation, and Liberation 2 is derived from them, so "Liberation
 * Sans" is Arimo's metrics, "Liberation Mono" Cousine's, "Liberation Serif" Tinos'.
 *
 * <p>fontconfig (the image's alias file) gives SWT the twin when it measures, but the SVG export draws through AWT
 * with the family name of the figure's SWT font (GMF's {@code GraphicsToGraphics2DAdaptor}), and AWT knows no alias:
 * the SVG would say {@code 'Dialog'}. So before a diagram's figures are used ({@link RenderOps#withEditParts}), every
 * figure whose own font names such a family gets the same font in the twin family (figure only: the notation keeps
 * its font name, a desktop Papyrus with Liberation shows Liberation). An edit part that refreshes its font later puts
 * the original back; the next use of the figures maps it again.
 */
final class FontAliases {
  private FontAliases() {
  }

  /** requested family (not in the image) -> the family drawn instead. */
  static final Map<String, String> ALIASES = Map.of("Liberation Sans", "Arimo", "Liberation Mono", "Cousine",
      "Liberation Serif", "Tinos");
  private static final Map<String, Boolean> AWT_HAS = new ConcurrentHashMap<>();
  private static final Map<String, Font> FONTS = new HashMap<>();
  private static Field fontField;

  /** Does AWT have this family (else it substitutes Dialog)? */
  static boolean awtHas(String family) {
    return AWT_HAS.computeIfAbsent(family,
        f -> new java.awt.Font(f, java.awt.Font.PLAIN, 10).getFamily().equalsIgnoreCase(f));
  }

  /** The family AWT measures and draws for a requested one: itself, its twin, or null if AWT has neither. */
  static String awtFamily(String requested) {
    if (awtHas(requested)) {
      return requested;
    }
    String twin = ALIASES.get(requested);
    return twin != null && awtHas(twin) ? twin : null;
  }

  /** The twin to use instead of the requested family, or null (AWT has the family, or there is no usable twin). */
  static String replacement(String requested) {
    String f = awtFamily(requested);
    return f == null || f.equals(requested) ? null : f;
  }

  /** Maps the fonts of all of a diagram's figures (every layer: shapes, connections, their labels). */
  static void apply(DiagramEditPart dep) {
    IFigure root = ((GraphicalEditPart) dep.getViewer().getRootEditPart()).getFigure();
    if (map(root)) {
      root.validate();
    }
  }

  private static boolean map(IFigure fig) {
    boolean changed = false;
    Font own = ownFont(fig);
    if (own != null && !own.isDisposed()) {
      FontData fd = own.getFontData()[0];
      String twin = replacement(fd.getName());
      if (twin != null) {
        fig.setFont(font(twin, fd));
        changed = true;
      }
    }
    for (Object c : (List<?>) fig.getChildren()) {
      changed |= map((IFigure) c);
    }
    return changed;
  }

  /** The figure's own font (draw2d's protected {@code Figure.font}), not the inherited one. */
  private static Font ownFont(IFigure fig) {
    if (!(fig instanceof Figure)) {
      return null;
    }
    try {
      if (fontField == null) {
        fontField = Figure.class.getDeclaredField("font");
        fontField.setAccessible(true);
      }
      return (Font) fontField.get(fig);
    } catch (ReflectiveOperationException | RuntimeException e) {
      return null;
    }
  }

  /** The twin font at the same height and style, kept for the process (like JFace's registries). */
  private static Font font(String family, FontData fd) {
    String key = family + "|" + fd.getHeight() + "|" + fd.getStyle();
    synchronized (FONTS) {
      return FONTS.computeIfAbsent(key, k -> new Font(Display.getDefault(), new FontData(family, fd.getHeight(),
          fd.getStyle())));
    }
  }
}
