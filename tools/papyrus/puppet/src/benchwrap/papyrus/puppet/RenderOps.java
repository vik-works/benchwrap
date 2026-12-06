// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.BiFunction;

import org.eclipse.draw2d.Connection;
import org.eclipse.draw2d.IFigure;
import org.eclipse.draw2d.geometry.PointList;
import org.eclipse.draw2d.geometry.PrecisionRectangle;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.gef.LayerConstants;
import org.eclipse.gef.editparts.LayerManager;
import org.eclipse.gmf.runtime.diagram.core.listener.DiagramEventBroker;
import org.eclipse.gmf.runtime.diagram.ui.OffscreenEditPartFactory;
import org.eclipse.gmf.runtime.diagram.ui.editparts.AbstractBorderedShapeEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.DiagramEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IBorderItemEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IGraphicalEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ShapeEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ConnectionEditPart;
import org.eclipse.gmf.runtime.diagram.ui.render.clipboard.DiagramSVGGenerator;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.infra.gmfdiag.common.utils.DiagramUtils;
import org.eclipse.swt.graphics.Rectangle;
import org.eclipse.swt.widgets.Shell;
import org.eclipse.uml2.uml.NamedElement;

import benchwrap.puppet.core.Json;

/**
 * SVG and hit-test map of a Papyrus GMF diagram, both from one offscreen edit-part tree built by GMF's public
 * {@link OffscreenEditPartFactory} (what {@code CopyToImageUtil} and Papyrus' "export all diagrams" use). The SVG comes
 * from {@link DiagramSVGGenerator} over the diagram's primary edit parts, clipped to {@link #crop} (the diagram's frame +
 * 6 px, or GMF's figures + 10 px; printable-layer coordinates); the map gives every view's figure in the same
 * coordinates minus that rectangle's origin, i.e. in SVG user units.
 */
final class RenderOps {

  private RenderOps() {
  }

  /** A diagram's offscreen edit-part tree, kept alive like an open editor's (see {@link #withEditParts}). */
  private static final class Live {
    final Shell shell;
    final DiagramEditPart dep;
    final SequenceGrid.Handle grid; // no grid management on sequence diagrams (SequenceGrid)

    Live(Shell shell, DiagramEditPart dep) {
      this.shell = shell;
      this.dep = dep;
      this.grid = new SequenceGrid.Handle(dep);
    }
  }

  private static final java.util.Map<Diagram, Live> live = new java.util.IdentityHashMap<>();

  /**
   * Run {@code f} on the diagram's offscreen edit parts. The tree is created once per diagram and kept, like the edit
   * parts of an open Papyrus editor: Papyrus' edit policies make unprotected notation writes when edit parts come
   * and go (stereotype comment shapes, automatic notation), so recreating them for every request would rewrite the
   * notation behind the command stack's back and later undos would fail ("rolled back, concurrent write"). Kept
   * edit parts follow the model through GMF's DiagramEventBroker, as in the desktop editor.
   */
  static <T> T withEditParts(ModelService.Session s, Diagram d, BiFunction<DiagramEditPart, DiagramSVGGenerator, T> f) {
    sweep();
    Live l = live.get(d);
    if (l == null) {
      Shell shell = new Shell();
      try {
        l = new Live(shell, OffscreenEditPartFactory.getInstance().createDiagramEditPart(d, shell));
      } catch (RuntimeException e) {
        shell.dispose();
        throw e;
      }
      live.put(d, l);
    }
    l.grid.check();
    l.dep.getViewer().flush();
    hideScrollBars(l.dep);
    FontAliases.apply(l.dep);
    l.dep.getFigure().validate();
    try {
      return f.apply(l.dep, new DiagramSVGGenerator(l.dep));
    } finally {
      l.grid.check();
    }
  }

  /**
   * Shape compartments are scroll panes; offscreen, GMF lays them out without the editor's viewport and often shows
   * their scroll bars (IBD frames). A picture has nothing to scroll: hide them (figure only, the model is untouched).
   */
  private static void hideScrollBars(DiagramEditPart dep) {
    for (Object ep : dep.getViewer().getEditPartRegistry().values()) {
      if (ep instanceof IGraphicalEditPart) {
        IFigure fig = ((IGraphicalEditPart) ep).getFigure();
        if (fig instanceof org.eclipse.gmf.runtime.diagram.ui.figures.ResizableCompartmentFigure) {
          org.eclipse.draw2d.ScrollPane sp = ((org.eclipse.gmf.runtime.diagram.ui.figures.ResizableCompartmentFigure) fig)
              .getScrollPane();
          if (sp != null && sp.getHorizontalScrollBarVisibility() != org.eclipse.draw2d.ScrollPane.NEVER) {
            sp.setScrollBarVisibility(org.eclipse.draw2d.ScrollPane.NEVER);
          }
        }
      }
    }
  }

  /** Create the edit parts of every diagram of a model now (at open), so their first-time writes precede any edit. */
  static void warmUp(ModelService.Session s, int max) {
    int n = 0;
    for (Diagram d : ModelService.diagramsOf(s)) {
      if (n++ >= max) {
        break;
      }
      try {
        withEditParts(s, d, (dep, gen) -> null);
      } catch (RuntimeException e) {
        PuppetApplication.log("warm-up of " + ModelService.id(d) + ": " + e);
      }
    }
  }

  /** Drop the edit parts of diagrams that are gone (deleted, creation undone) or whose model was closed. */
  static void sweep() {
    for (java.util.Iterator<java.util.Map.Entry<Diagram, Live>> it = live.entrySet().iterator(); it.hasNext();) {
      java.util.Map.Entry<Diagram, Live> e = it.next();
      if (e.getKey().eResource() == null) {
        dispose(e.getValue());
        it.remove();
      }
    }
  }

  static void disposeAll(ModelService.Session s) {
    for (java.util.Iterator<java.util.Map.Entry<Diagram, Live>> it = live.entrySet().iterator(); it.hasNext();) {
      java.util.Map.Entry<Diagram, Live> e = it.next();
      if (e.getKey().eResource() == null || e.getKey().eResource().getResourceSet() == s.modelSet) {
        dispose(e.getValue());
        it.remove();
      }
    }
    if (s.editor == null) {
      DiagramEventBroker.stopListening(s.domain);
    }
  }

  private static void dispose(Live l) {
    l.grid.dispose();
    try {
      l.dep.deactivate();
    } catch (RuntimeException e) {
      PuppetApplication.log("dispose edit parts: " + e);
    }
    l.shell.dispose();
  }

  /** View types of a diagram's frame: the SysML diagram frame, a sequence diagram's Interaction, a StateMachine. */
  static final java.util.Set<String> FRAME_TYPES = java.util.Set.of(DiagramFrameEditPart.VISUAL_ID, "Interaction_Shape",
      "StateMachine_Shape");
  /** Space around the frame in the export (GMF's own margin around the figures is 10). */
  static final int FRAME_MARGIN = 6;

  static boolean isFrame(View v) {
    return v != null && v.eContainer() instanceof Diagram && FRAME_TYPES.contains(v.getType());
  }

  /**
   * The exported part of the diagram (absolute, printable-layer coordinates), the same for /svg and /svgmap. A diagram
   * with a frame (top-level views of {@link #FRAME_TYPES}): the frames' union plus {@link #FRAME_MARGIN}, grown to
   * whatever visible lies outside (a shape, label or edge whose figure shows, with a size, and for a label some
   * text). Otherwise GMF's {@code calculateImageRectangle} (figures + 10 px). GMF's rectangle is larger than the frame
   * also when nothing visible lies outside: it takes every top-level figure's bounds, painted or not (a sequence
   * diagram's grid compartment, {@code GRILLING}, paints nothing and has the bounds 0, 0, 50, 1000), see README
   * "Cropping".
   */
  @SuppressWarnings("unchecked")
  static Rectangle crop(DiagramEditPart dep, DiagramSVGGenerator gen) {
    List<IGraphicalEditPart> parts = dep.getPrimaryEditParts();
    IFigure layer = layer(dep);
    PrecisionRectangle frame = null;
    for (IGraphicalEditPart ep : parts) {
      if (isFrame(ep.getNotationView()) && ep.getFigure() != null && ep.getFigure().isShowing()) {
        PrecisionRectangle b = absBox(ep, layer);
        frame = frame == null ? b : (PrecisionRectangle) frame.union(b);
      }
    }
    if (frame == null) {
      return gen.calculateImageRectangle(parts);
    }
    org.eclipse.draw2d.geometry.Rectangle r = new org.eclipse.draw2d.geometry.Rectangle(frame.x, frame.y,
        frame.width, frame.height);
    for (Object o : dep.getViewer().getEditPartRegistry().values()) {
      if (!(o instanceof IGraphicalEditPart) || o instanceof DiagramEditPart) {
        continue;
      }
      IGraphicalEditPart ep = (IGraphicalEditPart) o;
      IFigure fig = ep.getFigure();
      View v = ep.getNotationView();
      if (fig == null || !fig.isShowing() || v == null || !v.isVisible() || isFrame(v)) {
        continue;
      }
      if (fig instanceof org.eclipse.gmf.runtime.draw2d.ui.figures.WrappingLabel
          && blank(((org.eclipse.gmf.runtime.draw2d.ui.figures.WrappingLabel) fig).getText())
          || fig instanceof org.eclipse.draw2d.Label && blank(((org.eclipse.draw2d.Label) fig).getText())) {
        continue;
      }
      PrecisionRectangle b;
      if (ep instanceof ConnectionEditPart) {
        b = new PrecisionRectangle(fig.getBounds());
        fig.translateToAbsolute(b);
        layer.translateToRelative(b);
      } else {
        b = absBox(ep, layer);
      }
      if (b.width <= 0 || b.height <= 0 || r.contains(b)) {
        continue;
      }
      if (!(ep instanceof ConnectionEditPart) && !(ep instanceof ShapeEditPart) && !visibleLabelOrShape(fig)) {
        continue; // compartments and other containers: their content is looked at itself
      }
      r.union(b);
    }
    r.expand(FRAME_MARGIN, FRAME_MARGIN);
    return new Rectangle(r.x, r.y, r.width, r.height);
  }

  private static boolean visibleLabelOrShape(IFigure fig) {
    return fig instanceof org.eclipse.gmf.runtime.draw2d.ui.figures.WrappingLabel
        || fig instanceof org.eclipse.draw2d.Label;
  }

  private static boolean blank(String s) {
    return s == null || s.isBlank();
  }

  @SuppressWarnings("unchecked")
  static byte[] svg(String di, String uid) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    return withEditParts(s, d, (dep, gen) -> {
      List<IGraphicalEditPart> parts = dep.getPrimaryEditParts();
      Rectangle rect = crop(dep, gen);
      gen.createSWTImageDescriptorForParts(parts, rect);
      ByteArrayOutputStream out = new ByteArrayOutputStream();
      gen.stream(out);
      return withEmbeddedFonts(out.toByteArray());
    });
  }

  /** The image's fonts, each with the metric-compatible font a viewer more likely has, should the embedded one fail. */
  private static final String[][] FALLBACKS = { { "Arimo", "Arial, Helvetica, sans-serif" },
      { "Cousine", "'Courier New', Courier, monospace" },
      { "Liberation Sans", "Arial, Helvetica, sans-serif" },
      { "Liberation Mono", "'Courier New', Courier, monospace" } };
  /**
   * Where the image keeps the fonts to embed (tools/papyrus/docker/svg-fonts.sh): fonts.txt = family|embedded
   * family|weight|style|file.
   */
  static final java.nio.file.Path FONT_DIR = java.nio.file.Path.of(System.getProperty("puppet.svgFonts",
      "/usr/share/benchwrap/fonts"));

  /** The embedded subsets of one family the SVG names: their family name and @font-face rules (weight/style). */
  private static final class Face {
    final String embedded;
    final List<String> rules = new ArrayList<>();

    Face(String embedded) {
      this.embedded = embedded;
    }
  }

  /** family -> its embedded subsets, read once; empty without the font directory. */
  private static java.util.Map<String, Face> fontFaces;

  /**
   * Makes the SVG render as it was laid out on any machine: Batik names one family per text
   * ({@code font-family="'Cousine'"}) and a viewer without that font would use another one with other advances,
   * leaving gaps or overlaps between the coloured runs of a label (positioned for these metrics). So a
   * {@code <style>} with {@code @font-face} rules carrying the fonts (Latin WOFF2 subsets, as data URIs) goes in,
   * only for the families the SVG uses. Each {@code font-family} then lists the family, the embedded subset's name
   * where it differs (a text that names "Liberation Sans" gets the Arimo subset), and the metric twin a viewer more
   * likely has.
   */
  static byte[] withEmbeddedFonts(byte[] svg) {
    String s = new String(svg, java.nio.charset.StandardCharsets.UTF_8);
    StringBuilder css = new StringBuilder();
    java.util.Map<String, Face> faces = fontFaces();
    java.util.Set<String> families = new java.util.LinkedHashSet<>(faces.keySet());
    for (String[] f : FALLBACKS) {
      families.add(f[0]);
    }
    for (String fam : families) {
      String attr = "font-family=\"'" + fam + "'\"";
      if (!s.contains(attr)) {
        continue;
      }
      Face face = faces.get(fam);
      StringBuilder list = new StringBuilder("'").append(fam).append('\'');
      if (face != null) {
        for (String rule : face.rules) { // bold, italic only where some text is
          if ((!rule.contains("font-weight:bold") || s.contains("font-weight=\"bold\""))
              && (!rule.contains("font-style:italic") || s.contains("font-style=\"italic\""))) {
            css.append(rule).append('\n');
          }
        }
        if (!face.embedded.equals(fam)) {
          list.append(", '").append(face.embedded).append('\'');
        }
      }
      for (String[] f : FALLBACKS) {
        if (f[0].equals(fam)) {
          list.append(", ").append(f[1]);
        }
      }
      s = s.replace(attr, "font-family=\"" + list + "\"");
    }
    if (css.length() > 0) {
      int svgTag = s.indexOf("<svg");
      int end = svgTag < 0 ? -1 : s.indexOf('>', svgTag);
      if (end > 0) {
        s = s.substring(0, end + 1) + "<style type=\"text/css\"><![CDATA[\n" + css + "]]></style>"
            + s.substring(end + 1);
      }
    }
    return s.getBytes(java.nio.charset.StandardCharsets.UTF_8);
  }

  private static synchronized java.util.Map<String, Face> fontFaces() {
    if (fontFaces != null) {
      return fontFaces;
    }
    java.util.Map<String, Face> out = new java.util.LinkedHashMap<>();
    java.nio.file.Path index = FONT_DIR.resolve("fonts.txt");
    try {
      if (java.nio.file.Files.exists(index)) {
        for (String line : java.nio.file.Files.readAllLines(index)) {
          String[] p = line.split("\\|");
          if (p.length != 5) {
            continue;
          }
          byte[] font = java.nio.file.Files.readAllBytes(FONT_DIR.resolve(p[4]));
          out.computeIfAbsent(p[0], k -> new Face(p[1])).rules.add("@font-face{font-family:'" + p[1]
              + "';font-weight:" + p[2] + ";font-style:" + p[3] + ";src:url(data:font/woff2;base64,"
              + java.util.Base64.getEncoder().encodeToString(font) + ") format('woff2');}");
        }
      }
    } catch (java.io.IOException e) {
      PuppetApplication.log("SVG fonts from " + FONT_DIR + ": " + e);
    }
    PuppetApplication.log("SVG export embeds the fonts " + out.keySet() + " (" + FONT_DIR + ")");
    fontFaces = out;
    return out;
  }

  /** The printable layers: the coordinate space of the SVG export (before cropping) and of notation bounds. */
  static IFigure layer(DiagramEditPart dep) {
    @SuppressWarnings("unchecked")
    List<IGraphicalEditPart> parts = dep.getPrimaryEditParts();
    return parts.isEmpty() ? dep.getFigure()
        : LayerManager.Helper.find(parts.get(0)).getLayer(LayerConstants.PRINTABLE_LAYERS);
  }

  /** A shape's box in absolute diagram coordinates (the main figure for bordered shapes, i.e. without ports). */
  static PrecisionRectangle absBox(IGraphicalEditPart ep, IFigure layer) {
    IFigure fig = ep.getFigure();
    IFigure main = ep instanceof AbstractBorderedShapeEditPart && !(ep instanceof IBorderItemEditPart)
        ? ((AbstractBorderedShapeEditPart) ep).getMainFigure() : fig;
    PrecisionRectangle b = new PrecisionRectangle(main.getBounds());
    main.translateToAbsolute(b);
    layer.translateToRelative(b);
    return b;
  }

  /**
   * The hit-test map in the contract's shape (core/docs/puppet-api.md §2.8): {width, height, origin, elements}, element
   * coordinates in SVG pixels (absolute diagram coordinate minus origin). MapElement: {uid, name, targetId,
   * semanticId, type, icon, depth, parent, kind: node|port|edge|note, source?, target?, box? | points?} plus
   * stereotypes, metaclass and viewType (Papyrus' visual id). semanticId = targetId (a UML part is a model element
   * of its own, unlike Capella's Part).
   */
  @SuppressWarnings("unchecked")
  static Object svgmap(String di, String uid) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    return withEditParts(s, d, (dep, gen) -> {
      List<IGraphicalEditPart> parts = dep.getPrimaryEditParts();
      Rectangle rect = crop(dep, gen);
      IFigure layer = layer(dep);
      List<Object> items = new ArrayList<>();
      List<Object> frames = new ArrayList<>();
      for (Object o : dep.getViewer().getEditPartRegistry().entrySet()) {
        Map.Entry<?, ?> en = (Map.Entry<?, ?>) o;
        if (!(en.getKey() instanceof View) || !(en.getValue() instanceof IGraphicalEditPart)) {
          continue;
        }
        View v = (View) en.getKey();
        IGraphicalEditPart ep = (IGraphicalEditPart) en.getValue();
        boolean edge = ep instanceof ConnectionEditPart;
        // shapes and edges only: compartments and labels belong to their shape (as in the Capella map)
        if (!(ep instanceof ShapeEditPart) && !edge || v instanceof Diagram || !v.isVisible()) {
          continue;
        }
        if (ep.getFigure() == null || !ep.getFigure().isShowing()) {
          continue;
        }
        EObject sem = v.getElement();
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("uid", ModelService.id(v));
        boolean sysmlFrame = DiagramFrameEditPart.VISUAL_ID.equals(v.getType());
        m.put("name", sem == null ? (sysmlFrame ? DiagramFrameEditPart.title(v) : null) : ModelService.name(sem));
        m.put("targetId", sem == null ? null : ModelService.id(sem));
        m.put("semanticId", sem == null ? null : ModelService.id(sem));
        m.put("type", sem == null ? null : ModelService.typeName(sem));
        m.put("icon", sem == null ? null : Icons.key(s, sem));
        int depth = 0;
        View parent = null;
        for (EObject pv = v.eContainer(); pv instanceof View && !(pv instanceof Diagram); pv = pv.eContainer()) {
          if (isShape(dep, (View) pv)) {
            depth++;
            if (parent == null) {
              parent = (View) pv;
            }
          }
        }
        m.put("depth", depth);
        m.put("parent", parent == null ? null : ModelService.id(parent));
        IFigure fig = ep.getFigure();
        if (edge) {
          m.put("kind", "edge");
          View src = ((org.eclipse.gmf.runtime.notation.Edge) v).getSource();
          View tgt = ((org.eclipse.gmf.runtime.notation.Edge) v).getTarget();
          m.put("source", ModelService.id(src));
          m.put("target", ModelService.id(tgt));
          PointList pl = ((Connection) fig).getPoints().getCopy();
          fig.translateToAbsolute(pl);
          layer.translateToRelative(pl);
          List<Object> pts = new ArrayList<>();
          for (int i = 0; i < pl.size(); i++) {
            pts.add(List.of(r2(pl.getPoint(i).preciseX() - rect.x), r2(pl.getPoint(i).preciseY() - rect.y)));
          }
          m.put("points", pts);
        } else {
          PrecisionRectangle b = absBox(ep, layer);
          m.put("kind", ep instanceof IBorderItemEditPart ? "port" : sem == null ? "note" : "node");
          m.put("box", List.of(r2(b.preciseX() - rect.x), r2(b.preciseY() - rect.y), r2(b.preciseWidth()),
              r2(b.preciseHeight())));
        }
        m.put("metaclass", sem == null ? null : sem.eClass().getName());
        m.put("stereotypes", sem == null ? List.of() : ModelService.stereotypes(sem));
        m.put("viewType", v.getType()); // Papyrus visual id, e.g. Class_Shape, Property_Shape, Association_Edge
        (sysmlFrame ? frames : items).add(m);
      }
      items.addAll(frames); // last: a hit test that ties (a frame as large as its state machine) picks the content
      return Json.obj("width", rect.width, "height", rect.height, "origin", List.of(rect.x, rect.y), "elements", items,
          "diagram", ModelService.describe(s, d), "context", ModelService.id(DiagramUtils.getOwner(d)));
    });
  }

  private static boolean isShape(DiagramEditPart dep, View v) {
    Object ep = dep.getViewer().getEditPartRegistry().get(v);
    return ep instanceof ShapeEditPart;
  }

  private static double r2(double v) {
    return Math.round(v * 100) / 100.0;
  }
}
