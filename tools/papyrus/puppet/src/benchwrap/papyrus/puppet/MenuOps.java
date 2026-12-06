// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.edit.command.SetCommand;
import org.eclipse.gmf.runtime.common.core.command.ICommand;
import org.eclipse.gmf.runtime.emf.type.core.ElementTypeRegistry;
import org.eclipse.gmf.runtime.emf.type.core.IClientContext;
import org.eclipse.gmf.runtime.emf.type.core.IElementType;
import org.eclipse.gmf.runtime.emf.type.core.requests.CreateElementRequest;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.NotationPackage;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.infra.services.edit.context.TypeContext;
import org.eclipse.papyrus.infra.services.edit.service.ElementEditServiceUtils;
import org.eclipse.papyrus.infra.services.edit.service.IElementEditService;
import org.eclipse.ui.ISharedImages;
import org.eclipse.ui.PlatformUI;
import org.eclipse.uml2.uml.NamedElement;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Server;
import benchwrap.puppet.core.Ui;

/**
 * The model explorer's context menu ({@code /menu}, {@code /menuRun}), with the Capella puppet's contract.
 *
 * Capella's puppet reads and clicks the real SWT menu of Capella's explorer. That is not possible here: Papyrus'
 * Model Explorer is a page-book view that only has a page (and a menu) for an active Papyrus multi-diagram editor, and
 * its handlers (New Child, Delete, Rename, ...) are enabled only while that view is the active part. The puppet's
 * models are headless sessions without an editor (see {@link ModelService}), so the menu is put together from what
 * Papyrus' menu is built from, through the same services:
 * <ul>
 * <li>New Child: the creation menu models ({@link CreateOps#creatable}: the same folders, filters, element types and
 * edit-service check as Papyrus' New Child menu), one submenu per folder;</li>
 * <li>New Diagram: the architecture framework's view prototypes ({@link KindOps#kinds}), mode {@code newDiagram};</li>
 * <li>Rename: mode {@code rename}, the browser asks for the name and sends it as {@code value} (Papyrus opens a dialog
 * there); the name is set through the edit service;</li>
 * <li>Delete: mode {@code delete} (the browser confirms, then {@code /deleteElement}).</li>
 * </ul>
 * On a diagram view: Select in Model Explorer, New Child, New Diagram, Delete from Diagram, Delete from Model. Items
 * that would change a read-only file (an imported model, a profile, a library) are listed disabled.
 */
final class MenuOps {

  private MenuOps() {
  }

  private static final String RENAME_ICON = "platform:/plugin/org.eclipse.papyrus.views.modelexplorer/icons/etool16/rename.gif";
  private static final String NEW_DIAGRAM_ICON = "platform:/plugin/org.eclipse.papyrus.infra.viewpoints.policy/icons/NewDiagram.gif";
  private static final String SELECT_ICON = "platform:/plugin/org.eclipse.papyrus.views.modelexplorer/icons/etool16/forward.gif";

  static void routes(Map<String, Server.Route> routes) {
    routes.put("/menu", r -> Ui.call(() -> list(r.model(), r.q.getOrDefault("where", "tree"), r.q.get("uid"),
        r.q.get("target"))));
    routes.put("/menuRun", r -> {
      @SuppressWarnings("unchecked")
      Map<String, Object> in = (Map<String, Object>) Json.parse(r.body());
      @SuppressWarnings("unchecked")
      List<String> path = (List<String>) in.get("path");
      Object value = in.get("value");
      return Ui.call(() -> run(r.model(), r.q.getOrDefault("where", "tree"), r.q.get("uid"), r.q.get("target"), path,
          value == null ? null : value.toString()));
    });
  }

  /** One menu entry; {@code action} runs a leaf (mode run or rename) and returns the ids it created. */
  private static final class Item {
    final String label;
    final String mode;
    boolean enabled = true;
    String icon;
    String id;
    final List<Item> children = new ArrayList<>();
    Action action;

    Item(String label, String mode) {
      this.label = label;
      this.mode = mode;
    }

    Item off(boolean disabled) {
      enabled = enabled && !disabled;
      return this;
    }
  }

  private interface Action {
    List<String> run(String value) throws Exception;
  }

  private static final Item SEP = new Item(null, null);

  // ---------------------------------------------------------------------------------------------------------- list

  static Object list(String di, String where, String uid, String target) throws Exception {
    long t0 = System.nanoTime();
    List<Item> items = build(ModelService.session(di), where, uid, target);
    return Json.obj("ms", (System.nanoTime() - t0) / 1_000_000, "items", json(items));
  }

  private static List<Object> json(List<Item> items) {
    List<Object> out = new ArrayList<>();
    for (Item it : items) {
      if (it == SEP) {
        if (!out.isEmpty() && !((Map<?, ?>) out.get(out.size() - 1)).containsKey("sep")) {
          out.add(Json.obj("sep", true));
        }
        continue;
      }
      Map<String, Object> m = Json.obj("label", it.label, "enabled", it.enabled, "mode", it.mode, "icon", it.icon);
      if (it.id != null) {
        m.put("id", it.id);
      }
      if ("sub".equals(it.mode)) {
        m.put("children", json(it.children));
      }
      out.add(m);
    }
    if (!out.isEmpty() && ((Map<?, ?>) out.get(out.size() - 1)).containsKey("sep")) {
      out.remove(out.size() - 1);
    }
    return out;
  }

  private static List<Item> build(ModelService.Session s, String where, String uid, String target) throws Exception {
    List<Item> out = new ArrayList<>();
    if ("diagram".equals(where)) {
      if (target == null || target.isEmpty()) {
        return out; // the background: nothing of Papyrus' explorer menu applies
      }
      EObject v = ModelService.find(s, target);
      EObject e = v instanceof View ? ((View) v).getElement() : null;
      if (e == null) {
        return out; // a note, a comment link, ...: no model element behind it
      }
      boolean ro = ResourceOps.readOnly(s, e);
      Item select = new Item("Select in Model Explorer", "select");
      select.icon = Icons.keyOfUri(null, SELECT_ICON);
      out.add(select);
      out.add(SEP);
      out.addAll(newChild(s, e, ro));
      out.add(newDiagram(s, e, ro));
      out.add(SEP);
      Item fromDiagram = new Item("Delete from Diagram", "deleteFromDiagram");
      fromDiagram.off(ResourceOps.readOnly(s, v));
      out.add(fromDiagram);
      out.add(delete(s, e, "Delete from Model", ro));
      return out;
    }
    EObject o = ModelService.find(s, target);
    boolean ro = ResourceOps.readOnly(s, o);
    if (!(o instanceof Diagram)) {
      out.addAll(newChild(s, o, ro));
      out.add(newDiagram(s, o, ro));
    }
    out.add(delete(s, o, "Delete", ro));
    out.add(SEP);
    out.add(rename(s, o, ro));
    return out;
  }

  /**
   * The creation menus, as Papyrus' explorer shows them: one submenu per root folder ("New Child", "SysML 1.6 Child",
   * ...), its sub-folders nested, an element type that fits more than one containment of the parent as a submenu
   * "As &lt;feature&gt;" (Papyrus' CreationMenuFactory does the same). Relationships (they need a target) are left out.
   */
  @SuppressWarnings("unchecked")
  private static List<Item> newChild(ModelService.Session s, EObject parent, boolean ro) throws Exception {
    List<Item> roots = new ArrayList<>();
    Map<String, Object> c = ro ? Map.of("types", List.of())
        : (Map<String, Object>) CreateOps.creatable(s.di, ModelService.id(parent));
    IClientContext ctx = TypeContext.getContext(parent);
    for (Map<String, Object> t : (List<Map<String, Object>>) c.get("types")) {
      String group = (String) t.get("group");
      List<String> folders = List.of((group == null || group.isEmpty() ? "New Child" : group).split(" / "));
      List<Item> level = roots;
      Item at = null;
      for (String f : folders) {
        Item sub = null;
        for (Item k : level) {
          if ("sub".equals(k.mode) && k.label.equals(f)) {
            sub = k;
          }
        }
        if (sub == null) {
          sub = new Item(f, "sub");
          if (at == null) {
            sub.icon = sharedIcon(ISharedImages.IMG_OBJ_ADD);
          }
          level.add(sub);
        }
        at = sub;
        level = sub.children;
      }
      String label = (String) t.get("label");
      String type = (String) t.get("type");
      String role = (String) t.get("role");
      String icon = (String) t.get("icon");
      List<EReference> refs = role == null ? containments(s, parent, type, ctx) : List.of();
      if (refs.size() > 1) {
        Item sub = new Item(label, "sub");
        sub.icon = icon;
        for (EReference r : refs) {
          sub.children.add(createItem(s, parent, "As " + r.getName(), icon, type, r.getName(), label));
        }
        at.children.add(sub);
      } else {
        for (Item k : at.children) {
          if (k.label.equals(label)) {
            label = label + " (" + (role != null ? role : type) + ")"; // menuRun finds items by label
          }
        }
        at.children.add(createItem(s, parent, label, icon, type, role, (String) t.get("label")));
      }
    }
    if (roots.isEmpty()) {
      Item none = new Item("New Child", "sub");
      none.icon = sharedIcon(ISharedImages.IMG_OBJ_ADD);
      roots.add(none.off(true));
    }
    return roots;
  }

  private static Item createItem(ModelService.Session s, EObject parent, String label, String icon, String type,
      String role, String what) {
    Item leaf = new Item(label, "run");
    leaf.icon = icon;
    leaf.id = type;
    leaf.action = value -> {
      EObject o = CreateOps.create(s, parent, type, value, role);
      String id = ModelService.id(o);
      ChangeFeed.annotateTarget(id);
      ChangeFeed.annotate("summary", "New " + what + (role == null ? "" : " as " + role) + " in “" + display(parent)
          + "”");
      return List.of(id);
    };
    return leaf;
  }

  /** The parent's containments an element of this type can go in, where the edit service would create it. */
  private static List<EReference> containments(ModelService.Session s, EObject parent, String typeId,
      IClientContext ctx) {
    List<EReference> out = new ArrayList<>();
    IElementType t = ElementTypeRegistry.getInstance().getType(typeId);
    IElementEditService svc = ElementEditServiceUtils.getCommandProvider(parent, ctx);
    if (t == null || t.getEClass() == null || svc == null) {
      return out;
    }
    List<EReference> fits = new ArrayList<>();
    for (EReference r : parent.eClass().getEAllContainments()) {
      if (r.getEReferenceType().isSuperTypeOf(t.getEClass())) {
        fits.add(r);
      }
    }
    if (fits.size() < 2) {
      return fits;
    }
    for (EReference r : fits) {
      ICommand c = svc.getEditCommand(new CreateElementRequest(s.domain, parent, t, r));
      if (c != null && c.canExecute()) {
        out.add(r);
      }
    }
    return out;
  }

  /** New Diagram: the view prototypes for the element; labelled by kind name, which /createDiagram takes. */
  @SuppressWarnings("unchecked")
  private static Item newDiagram(ModelService.Session s, EObject owner, boolean ro) {
    Item root = new Item("New Diagram", "sub");
    root.icon = Icons.keyOfUri(null, NEW_DIAGRAM_ICON);
    if (ro) {
      return root.off(true);
    }
    Map<String, Object> k = (Map<String, Object>) KindOps.kinds(s.di, ModelService.id(owner));
    for (Map<String, Object> kind : (List<Map<String, Object>>) k.get("kinds")) {
      String name = (String) kind.get("name");
      Item leaf = new Item(name, "newDiagram");
      leaf.icon = (String) kind.get("icon");
      leaf.id = (String) kind.get("id");
      leaf.action = value -> {
        Map<String, Object> r = (Map<String, Object>) EditOps.createDiagramRoute(s.di, ModelService.id(owner), name,
            value);
        return List.of((String) r.get("uid"));
      };
      root.children.add(leaf);
    }
    root.off(root.children.isEmpty());
    return root;
  }

  private static Item rename(ModelService.Session s, EObject o, boolean ro) {
    Item it = new Item("Rename", "rename");
    it.icon = Icons.keyOfUri(null, RENAME_ICON);
    it.off(ro || !(o instanceof NamedElement || o instanceof Diagram));
    it.action = value -> {
      if (value == null || value.isBlank()) {
        throw new IllegalArgumentException("Rename needs the new name (value)");
      }
      String before = display(o);
      if (o instanceof Diagram) {
        Command c = SetCommand.create(s.domain, o, NotationPackage.Literals.DIAGRAM__NAME, value.trim());
        if (!c.canExecute()) {
          throw new IllegalStateException("cannot rename the diagram " + ModelService.id(o));
        }
        s.stack().execute(c);
      } else {
        ModelService.rename(s, o, value.trim());
      }
      ChangeFeed.annotateTarget(ModelService.id(o));
      ChangeFeed.annotate("summary", "Rename " + ModelService.typeName(o) + " “" + before + "” → “" + value.trim() + "”");
      return List.of();
    };
    return it;
  }

  private static Item delete(ModelService.Session s, EObject o, String label, boolean ro) {
    Item it = new Item(label, "delete");
    it.icon = sharedIcon(ISharedImages.IMG_TOOL_DELETE);
    if (ro || o.eContainer() == null && !(o instanceof Diagram)) {
      return it.off(true); // Papyrus' delete refuses read-only elements and a resource's root
    }
    if (!(o instanceof Diagram)) {
      try {
        Command c = DiagramOps.destroyCommand(s, o); // the model root, say, cannot be destroyed
        it.off(c == null || !c.canExecute());
      } catch (RuntimeException e) {
        it.off(true);
      }
    }
    return it;
  }

  // ----------------------------------------------------------------------------------------------------------- run

  static Object run(String di, String where, String uid, String target, List<String> path, String value)
      throws Exception {
    if (path == null || path.isEmpty()) {
      throw new IllegalArgumentException("missing body: {path:[label, …]}");
    }
    ModelService.Session s = ModelService.session(di);
    List<Item> items = build(s, where, uid, target);
    Item it = null;
    for (String label : path) {
      it = null;
      for (Item k : items) {
        if (k != SEP && k.label.equals(label)) {
          it = k;
        }
      }
      if (it == null) {
        throw new IllegalArgumentException("not in the menu: " + String.join(" ▸ ", path));
      }
      items = it.children;
    }
    if (it.action == null) {
      throw new IllegalStateException("“" + String.join(" ▸ ", path) + "” is not run here (" + it.mode + ")");
    }
    if (!it.enabled) {
      throw new IllegalStateException("“" + String.join(" ▸ ", path) + "” is disabled here");
    }
    Object top0 = s.stack().getUndoCommand();
    List<String> created = it.action.run(value);
    boolean changed = ChangeFeed.hasPending() || s.stack().getUndoCommand() != top0;
    return Json.obj("changed", changed, "created", created, "selection", created, "text", null, "interactions",
        Ui.drainEvents());
  }

  private static String sharedIcon(String name) {
    try {
      return Icons.key(PlatformUI.getWorkbench().getSharedImages().getImage(name));
    } catch (RuntimeException e) {
      return null;
    }
  }

  private static String display(EObject o) {
    String n = ModelService.name(o);
    return n == null || n.isEmpty() ? o.eClass().getName() : n;
  }
}
