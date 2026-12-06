// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.eclipse.draw2d.FigureUtilities;
import org.eclipse.draw2d.Graphics;
import org.eclipse.draw2d.IFigure;
import org.eclipse.draw2d.PositionConstants;
import org.eclipse.draw2d.geometry.Dimension;
import org.eclipse.draw2d.geometry.Insets;
import org.eclipse.draw2d.geometry.Rectangle;
import org.eclipse.papyrus.infra.gmfdiag.common.figure.node.PapyrusWrappingLabel;
import org.eclipse.papyrus.uml.diagram.common.figure.node.AutomaticCompartmentLayoutManager;
import org.eclipse.swt.graphics.Color;
import org.eclipse.swt.graphics.Font;
import org.eclipse.swt.graphics.FontData;
import org.eclipse.swt.graphics.FontMetrics;
import org.eclipse.swt.widgets.Display;

/**
 * A state machine label painted in coloured runs, the way the published EULYNX specifications print their state
 * machines: names the model marks as references (DB InfraGO's TextReferences annotation, see {@link TextReferences})
 * blue in the label's font, string literals red and {@code TRUE}/{@code FALSE} purple in the monospaced font,
 * operators and keywords ({@code := = <> <= >= AND OR NOT}) in the monospaced font in the label's colour, the rest
 * ({@code when(}, brackets, {@code /}, {@code entry}) plain. The monospaced font is "Cousine" at the label font's
 * height (Croscore, Apache-2.0: the PDFs' Courier New metrics, 600/1000 advances, as Arimo has their Arial's),
 * "Liberation Mono" where that is not installed (the same metrics). A label font named "Liberation Sans/Mono/Serif"
 * (older models' style sheets) is measured with its metric twin Arimo/Cousine/Tinos when AWT lacks it
 * ({@link FontAliases}).
 *
 * <p>A {@link PapyrusWrappingLabel} as far as the edit parts and direct edit know ({@code getText()} is the label's
 * whole text), but it lays out and paints the text itself: its text flow is kept, invisible, for the text. Lines break
 * at the text's newlines and, beyond a width limit, at token boundaries (after blanks, before {@code [}, after {@code /},
 * {@code )} and {@code ]}; inside a chunk that alone is too wide, between any two tokens; a single token wider than the
 * limit stays wider). The limit is the smaller of the wrap width ({@link #setWrapWidth}) and the width the parent
 * offers ({@code wHint}, the bounds when painting), so the preferred size is exactly what is painted.
 *
 * <p>Without references ({@code null}: no host of the label carries the annotation) the whole text is plain: a model
 * that is not EULYNX looks as Papyrus draws it.
 */
public class ColouredLabel extends PapyrusWrappingLabel {

  static final Color BLUE = new Color(0x00, 0x00, 0xFF);
  static final Color RED = new Color(0xE0, 0x00, 0x00);
  static final Color PURPLE = new Color(0x99, 0x00, 0x99);
  /** The monospaced fonts, the first one installed wins (SWT and AWT must both know it: they measure and draw). */
  static final List<String> MONOS = List.of("Cousine", "Liberation Mono");
  private static String mono;

  enum Kind {
    PLAIN, REF, LITERAL, BOOL, OP
  }

  private static final Pattern TOKEN = Pattern
      .compile("[ \\t]+|:=|<>|<=|>=|==|!=|&&|\\|\\||[\\p{L}\\p{N}_]+|.");
  private static final Set<String> OPERATORS = Set.of(":=", "<>", "<=", ">=", "==", "!=", "&&", "||", "=", "<", ">",
      "AND", "OR", "NOT", "XOR");
  private static final Set<String> BOOLS = Set.of("TRUE", "FALSE", "true", "false");
  private static final Map<String, Font> FONTS = new HashMap<>();

  private Set<String> refs;
  private int wrapWidth = -1;
  private boolean inStateShape;
  /** layouts by width limit until the next change; null at first (the super constructor calls setText) */
  private Map<Integer, List<Line>> layouts;

  public ColouredLabel() {
    getTextFigure().setVisible(false);
  }

  /** A label centred like Papyrus' {@code CenteredWrappedLabel} (the texts inside a State). */
  public static ColouredLabel centred() {
    ColouredLabel l = new ColouredLabel();
    l.setTextJustification(PositionConstants.CENTER);
    l.setAlignment(PositionConstants.CENTER);
    l.setTextWrap(true);
    l.inStateShape = true;
    return l;
  }

  /** The names to paint as references; {@code null} = no colouring at all. */
  public void setReferences(Set<String> names) {
    if (!Objects.equals(names, refs)) {
      refs = names;
      changed();
    }
  }

  /** The width to wrap at (pixels), or -1. */
  public void setWrapWidth(int w) {
    if (w != wrapWidth) {
      wrapWidth = w;
      changed();
    }
  }

  @Override
  public void setText(String text) {
    super.setText(text);
    changed();
  }

  @Override
  public void setFont(Font f) {
    super.setFont(f);
    changed();
  }

  @Override
  public void invalidate() {
    layouts = null;
    super.invalidate();
  }

  private void changed() {
    layouts = null;
    revalidate();
    repaint();
  }

  /** The text as painted: the lines joined by newlines (for /notation). */
  public String getDisplayedText() {
    List<Line> lines = layout(limit(-1));
    StringBuilder b = new StringBuilder();
    for (Line l : lines) {
      if (b.length() > 0) {
        b.append('\n');
      }
      for (Run r : l.runs) {
        b.append(r.text);
      }
    }
    return b.toString().replaceAll("[ \\t]+(?=\n|$)", "");
  }

  @Override
  public Dimension getPreferredSize(int wHint, int hHint) {
    if (getFont() == null || hasIcons()) {
      return super.getPreferredSize(wHint, hHint);
    }
    Insets in = getInsets();
    String t = getText();
    double w = 0;
    int h = 0;
    IFigure parent = getParent();
    if (inStateShape && wHint > 0 && parent != null
        && parent.getLayoutManager() instanceof AutomaticCompartmentLayoutManager
        && wHint == parent.getBounds().width - 40) {
      // Papyrus' layout of a State asks for the height at 40 px less than the width it then gives the label
      wHint = parent.getBounds().width;
    }
    if (t != null && !t.isEmpty()) {
      for (Line l : layout(limit(wHint > 0 ? wHint - in.getWidth() : -1))) {
        w = Math.max(w, l.width);
        h += l.height;
      }
    }
    int wi = (int) Math.ceil(w);
    preferredTextSize = new Dimension(wi, h); // WrappingLabel.layout() reads it
    return new Dimension(wi + in.getWidth(), h + in.getHeight());
  }

  @Override
  public void paintFigure(Graphics g) {
    super.paintFigure(g); // background, icons; the (invisible) text flow paints nothing
    String t = getText();
    if (t == null || t.isEmpty() || getFont() == null) {
      return;
    }
    Rectangle area = getClientArea();
    List<Line> lines = layout(limit(area.width));
    int textH = 0;
    for (Line l : lines) {
      textH += l.height;
    }
    int y = area.y;
    int align = getAlignment();
    if ((align & PositionConstants.TOP) == 0 && textH < area.height) {
      y += (align & PositionConstants.BOTTOM) != 0 ? area.height - textH : (area.height - textH) / 2;
    }
    int just = getTextJustification();
    g.pushState();
    for (Line l : lines) {
      double x = area.x;
      if (just == PositionConstants.CENTER) {
        x += (area.width - l.width) / 2;
      } else if (just == PositionConstants.RIGHT) {
        x += area.width - l.width;
      }
      // one string per stretch of runs of the same kind (a literal is one SVG text, not one per word)
      int i = 0;
      while (i < l.runs.size()) {
        Kind k = l.runs.get(i).kind;
        StringBuilder text = new StringBuilder();
        double w = 0;
        int j = i;
        for (; j < l.runs.size() && l.runs.get(j).kind == k; j++) {
          text.append(l.runs.get(j).text);
          w += l.runs.get(j).width;
        }
        String str = text.toString().stripTrailing();
        if (!str.isBlank()) {
          Font f = font(k);
          g.setFont(f);
          g.setForegroundColor(colour(k));
          g.drawString(str, (int) Math.round(x), y + l.ascent - ascent(f));
        }
        x += w;
        i = j;
      }
      y += l.height;
    }
    g.popState();
  }

  // ---------------------------------------------------------------- layout

  private static final class Run {
    final String text;
    final Kind kind;
    final double width;

    Run(String text, Kind kind, double width) {
      this.text = text;
      this.kind = kind;
      this.width = width;
    }

    boolean blank() {
      return text.isBlank();
    }
  }

  private static final class Line {
    final List<Run> runs = new ArrayList<>();
    double width; // without trailing blanks
    double fullWidth; // with them
    int height;
    int ascent;
    boolean wrapped; // begun by wrapping, not by a newline
  }

  private int limit(int available) {
    int l = Integer.MAX_VALUE;
    if (wrapWidth > 0) {
      l = wrapWidth;
    }
    if (available > 0) {
      l = Math.min(l, available);
    }
    return l;
  }

  private List<Line> layout(int limit) {
    if (layouts == null) {
      layouts = new HashMap<>();
    }
    return layouts.computeIfAbsent(limit, this::computeLayout);
  }

  private List<Line> computeLayout(int limit) {
    List<Line> lines = new ArrayList<>();
    String t = getText() == null ? "" : getText();
    for (String paragraph : t.split("\r?\n", -1)) {
      List<Run> runs = runs(paragraph);
      Line cur = new Line();
      lines.add(cur);
      int i = 0;
      while (i < runs.size()) {
        int j = i + 1; // the chunk [i, j): up to the next break opportunity
        while (j < runs.size() && !breakBefore(runs, j)) {
          j++;
        }
        double trimmed = 0;
        double full = 0;
        for (int k = i; k < j; k++) {
          full += runs.get(k).width;
          if (!runs.get(k).blank()) {
            trimmed = full;
          }
        }
        if (!cur.runs.isEmpty() && cur.fullWidth + trimmed > limit) {
          cur = new Line();
          cur.wrapped = true;
          lines.add(cur);
        }
        for (int k = i; k < j; k++) {
          Run r = runs.get(k);
          if (cur.runs.isEmpty() && r.blank() && cur.wrapped) {
            continue; // a wrapped line never starts with blanks
          }
          if (!cur.runs.isEmpty() && !r.blank() && trimmed > limit && cur.fullWidth + r.width > limit) {
            cur = new Line(); // a chunk too wide on its own: between any two tokens
            cur.wrapped = true;
            lines.add(cur);
          }
          add(cur, r);
        }
        i = j;
      }
    }
    Font base = getFont();
    for (Line l : lines) {
      int asc = ascent(base);
      int desc = descent(base);
      for (Run r : l.runs) {
        Font f = font(r.kind);
        asc = Math.max(asc, ascent(f));
        desc = Math.max(desc, descent(f));
      }
      l.ascent = asc;
      l.height = asc + desc;
    }
    return lines;
  }

  private static void add(Line l, Run r) {
    l.runs.add(r);
    l.fullWidth += r.width;
    if (!r.blank()) {
      l.width = l.fullWidth;
    }
  }

  /** Break opportunities: after blanks, before "[", after "/", after ")" or "]" (not before closing punctuation). */
  private static boolean breakBefore(List<Run> runs, int j) {
    Run r = runs.get(j);
    Run p = runs.get(j - 1);
    if (r.blank()) {
      return false;
    }
    if (p.blank()) {
      return true;
    }
    if (r.text.equals("[") || p.text.equals("/")) {
      return true;
    }
    return (p.text.equals(")") || p.text.equals("]")) && !")];,/".contains(r.text);
  }

  /** The paragraph's tokens, each with its kind and width. */
  private List<Run> runs(String paragraph) {
    List<String> toks = new ArrayList<>();
    List<Kind> kinds = new ArrayList<>();
    boolean[] ref = refMarks(paragraph);
    Matcher m = TOKEN.matcher(paragraph);
    boolean literal = false;
    while (m.find()) {
      String tok = m.group();
      Kind k;
      if (refs == null) {
        k = Kind.PLAIN;
      } else if (tok.equals("\"")) {
        k = Kind.LITERAL;
        literal = !literal;
      } else if (literal) {
        k = Kind.LITERAL;
      } else if (marked(ref, m.start(), m.end())) {
        k = Kind.REF;
      } else if (BOOLS.contains(tok)) {
        k = Kind.BOOL;
      } else if (OPERATORS.contains(tok)) {
        k = Kind.OP;
      } else {
        k = Kind.PLAIN;
      }
      toks.add(tok);
      kinds.add(k);
    }
    // blanks between two runs of the same kind belong to them (same font, so a stretch is painted as one string)
    for (int i = 1; i + 1 < toks.size(); i++) {
      if (toks.get(i).isBlank() && kinds.get(i - 1) == kinds.get(i + 1)) {
        kinds.set(i, kinds.get(i - 1));
      }
    }
    List<Run> out = new ArrayList<>();
    for (int i = 0; i < toks.size(); i++) {
      out.add(new Run(toks.get(i), kinds.get(i), width(toks.get(i), font(kinds.get(i)))));
    }
    return out;
  }

  /** The characters of the paragraph inside an occurrence of a referenced name (whole words only). */
  private boolean[] refMarks(String p) {
    boolean[] marks = new boolean[p.length()];
    if (refs == null) {
      return marks;
    }
    for (String name : refs) {
      if (name.isBlank()) {
        continue;
      }
      for (int i = p.indexOf(name); i >= 0; i = p.indexOf(name, i + 1)) {
        int e = i + name.length();
        if ((i == 0 || !word(p.charAt(i - 1))) && (e == p.length() || !word(p.charAt(e)))) {
          java.util.Arrays.fill(marks, i, e, true);
        }
      }
    }
    return marks;
  }

  private static boolean word(char c) {
    return Character.isLetterOrDigit(c) || c == '_';
  }

  private static boolean marked(boolean[] marks, int start, int end) {
    for (int i = start; i < end; i++) {
      if (!marks[i]) {
        return false;
      }
    }
    return end > start;
  }

  // ---------------------------------------------------------------- fonts and colours

  private Font font(Kind k) {
    Font base = getFont();
    return k == Kind.LITERAL || k == Kind.BOOL || k == Kind.OP ? mono(base) : base;
  }

  private Color colour(Kind k) {
    switch (k) {
    case REF:
      return BLUE;
    case LITERAL:
      return RED;
    case BOOL:
      return PURPLE;
    default:
      return getForegroundColor();
    }
  }

  /** The monospaced font at the height and style of the given font (kept for the process, like JFace's registries). */
  static Font mono(Font base) {
    FontData fd = base.getFontData()[0];
    String key = fd.getHeight() + "|" + fd.getStyle();
    synchronized (FONTS) {
      return FONTS.computeIfAbsent(key,
          x -> new Font(Display.getDefault(), new FontData(monoFamily(), fd.getHeight(), fd.getStyle())));
    }
  }

  /** The first of {@link #MONOS} that both SWT (fontconfig) and AWT have; the last one otherwise. */
  static synchronized String monoFamily() {
    if (mono == null) {
      mono = MONOS.get(MONOS.size() - 1);
      for (String f : MONOS) {
        boolean swt = Display.getDefault().getFontList(f, true).length > 0;
        boolean awt = new java.awt.Font(f, java.awt.Font.PLAIN, 10).getFamily().equalsIgnoreCase(f);
        if (swt && awt) {
          mono = f;
          break;
        }
      }
      PuppetApplication.log("state machine labels: monospaced font " + mono);
    }
    return mono;
  }

  /**
   * The advance width of a string as the SVG export draws it: GMF's {@code GraphicsToGraphics2DAdaptor} turns an SWT
   * font of h points into an AWT font of {@code (int) (h * dpi / 72)} pixels (7 pt: 9 px, not SWT's 9.33), and a
   * viewer lays the SVG text out with that size's unhinted advances. Measured with AWT at that size (fractional
   * metrics), so the runs of a line join up in the SVG; SWT's measure, scaled to that size, if AWT lacks the font.
   */
  static double width(String s, Font f) {
    FontData fd = f.getFontData()[0];
    int dpi = Integer.getInteger("org.eclipse.gmf.runtime.draw2d.ui.render.dpi", Display.getDefault().getDPI().x);
    float swtPx = fd.getHeight() * dpi / 72f;
    int px = (int) swtPx;
    java.awt.Font af = AWT_FONTS.computeIfAbsent(fd.getName() + "|" + fd.getStyle() + "|" + px, k -> {
      int style = ((fd.getStyle() & org.eclipse.swt.SWT.BOLD) != 0 ? java.awt.Font.BOLD : 0)
          | ((fd.getStyle() & org.eclipse.swt.SWT.ITALIC) != 0 ? java.awt.Font.ITALIC : 0);
      String name = FontAliases.awtFamily(fd.getName());
      java.awt.Font a = name == null ? null : new java.awt.Font(name, style, px);
      return a != null && a.getFamily().equalsIgnoreCase(name) ? a : null;
    });
    if (af == null || px <= 0) {
      return FigureUtilities.getTextWidth(s, f) * (px > 0 ? px / swtPx : 1);
    }
    return af.getStringBounds(s, FRC).getWidth();
  }

  private static final java.awt.font.FontRenderContext FRC = new java.awt.font.FontRenderContext(null, true, true);
  private static final Map<String, java.awt.Font> AWT_FONTS = new java.util.concurrent.ConcurrentHashMap<>();

  private static int ascent(Font f) {
    FontMetrics fm = FigureUtilities.getFontMetrics(f);
    return fm.getAscent() + fm.getLeading();
  }

  private static int descent(Font f) {
    return FigureUtilities.getFontMetrics(f).getDescent();
  }
}
