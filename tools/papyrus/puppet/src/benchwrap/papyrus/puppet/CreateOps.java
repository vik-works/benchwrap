// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.core.runtime.IAdaptable;
import org.eclipse.core.runtime.IProgressMonitor;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.gmf.runtime.common.core.command.CommandResult;
import org.eclipse.gmf.runtime.common.core.command.ICommand;
import org.eclipse.gmf.runtime.emf.commands.core.command.AbstractTransactionalCommand;
import org.eclipse.gmf.runtime.emf.type.core.ElementTypeRegistry;
import org.eclipse.gmf.runtime.emf.type.core.IClientContext;
import org.eclipse.gmf.runtime.emf.type.core.IElementType;
import org.eclipse.gmf.runtime.emf.type.core.requests.CreateElementRequest;
import org.eclipse.papyrus.infra.emf.gmf.command.GMFtoEMFCommandWrapper;
import org.eclipse.papyrus.infra.newchild.CreationMenuRegistry;
import org.eclipse.papyrus.infra.newchild.elementcreationmenumodel.CreateRelationshipMenu;
import org.eclipse.papyrus.infra.newchild.elementcreationmenumodel.CreationMenu;
import org.eclipse.papyrus.infra.newchild.elementcreationmenumodel.Folder;
import org.eclipse.papyrus.infra.newchild.elementcreationmenumodel.Menu;
import org.eclipse.papyrus.infra.services.edit.context.TypeContext;
import org.eclipse.papyrus.infra.services.edit.service.ElementEditServiceUtils;
import org.eclipse.papyrus.infra.services.edit.service.IElementEditService;
import org.eclipse.uml2.uml.NamedElement;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/**
 * "What can I create under this element" and "create it": the model explorer's New Child menu, without the menu.
 * Papyrus builds that menu from creation menu models ({@code .creationmenumodel}, e.g. SysML 1.6's "SysML 1.6 Child"
 * folder, shown when the SysML profile is applied) whose entries are element types; an entry is offered when the
 * model's element-type context includes the type and the edit service's create command can execute under the
 * element. The same check and the same command here, so the answer is SysML-aware (Block, part Property, Port,
 * Requirement, ConstraintBlock, ...) and creation runs Papyrus' advice (stereotype application, default names).
 * Relationship entries (they need a target picked in a dialog) are left out.
 */
final class CreateOps {

  private CreateOps() {
  }

  /** /creatable?id → {id, types:[{type, label, group, icon, role?, eClass}]}; {@code type} is what /create takes. */
  static Object creatable(String di, String id) throws Exception {
    ModelService.Session s = ModelService.session(di);
    EObject parent = ModelService.find(s, id);
    IClientContext ctx = TypeContext.getContext(parent);
    List<Object> out = new ArrayList<>();
    Set<String> seen = new LinkedHashSet<>();
    for (Folder f : CreationMenuRegistry.getInstance().getRootFolder()) {
      collect(s, parent, ctx, f, null, seen, out);
    }
    return Json.obj("id", id, "types", out);
  }

  private static void collect(ModelService.Session s, EObject parent, IClientContext ctx, Folder folder, String group,
      Set<String> seen, List<Object> out) {
    if (!folder.isVisible() || folder.getFilter() != null && !folder.getFilter().matches(parent)) {
      return;
    }
    String g = group == null ? folder.getLabel() : group + " / " + folder.getLabel();
    for (Menu m : folder.getMenu()) {
      if (m instanceof Folder) {
        collect(s, parent, ctx, (Folder) m, g, seen, out);
        continue;
      }
      if (!(m instanceof CreationMenu) || m instanceof CreateRelationshipMenu || !m.isVisible()
          || m.getFilter() != null && !m.getFilter().matches(parent)) {
        continue;
      }
      CreationMenu cm = (CreationMenu) m;
      if (cm.getElementType() == null) {
        continue;
      }
      IElementType t = ElementTypeRegistry.getInstance().getType(cm.getElementType().getIdentifier());
      if (t == null || !ctx.includes(t)) {
        continue;
      }
      String role = cm.getRole() == null || cm.getRole().isEmpty() ? null : cm.getRole();
      EReference ref = null;
      if (role != null) {
        EStructuralFeature rf = parent.eClass().getEStructuralFeature(role);
        if (!(rf instanceof EReference)) {
          continue;
        }
        ref = (EReference) rf;
      }
      String key = t.getId() + "|" + role;
      if (seen.contains(key)) {
        continue;
      }
      ICommand c = createCommand(s, parent, t, ref, ctx);
      if (c == null || !c.canExecute()) {
        continue;
      }
      seen.add(key);
      String icon = cm.getIcon() != null && !cm.getIcon().isBlank() ? Icons.keyOfUri(cm, cm.getIcon())
          : Icons.key(t.getIconURL());
      Map<String, Object> item = Json.obj("type", t.getId(), "label", cm.getLabel() == null ? t.getDisplayName()
          : cm.getLabel(), "group", g, "icon", icon, "eClass", t.getEClass() == null ? null : t.getEClass().getName());
      if (role != null) {
        item.put("role", role);
      }
      out.add(item);
    }
  }

  private static ICommand createCommand(ModelService.Session s, EObject parent, IElementType t, EReference ref,
      IClientContext ctx) {
    IElementEditService svc = ElementEditServiceUtils.getCommandProvider(parent, ctx);
    if (svc == null) {
      return null;
    }
    CreateElementRequest req = ref == null ? new CreateElementRequest(s.domain, parent, t)
        : new CreateElementRequest(s.domain, parent, t, ref);
    return svc.getEditCommand(req);
  }

  /**
   * Create an element of element type {@code typeId} under {@code container}, optionally named, as one command (one
   * undo step).
   */
  static EObject create(ModelService.Session s, EObject container, String typeId, String name, String role)
      throws Exception {
    IElementType t = ElementTypeRegistry.getInstance().getType(typeId);
    if (t == null) {
      throw new IllegalArgumentException("unknown element type " + typeId);
    }
    EReference ref = null;
    if (role != null && !role.isEmpty()) {
      EStructuralFeature rf = container.eClass().getEStructuralFeature(role);
      if (!(rf instanceof EReference) || !((EReference) rf).isContainment()) {
        throw new IllegalArgumentException(container.eClass().getName() + " has no containment " + role);
      }
      ref = (EReference) rf;
    }
    IClientContext ctx = TypeContext.getContext(container);
    IElementEditService svc = ElementEditServiceUtils.getCommandProvider(container, ctx);
    if (svc == null) {
      throw new IllegalArgumentException("no edit service for " + container.eClass().getName());
    }
    CreateElementRequest req = ref == null ? new CreateElementRequest(s.domain, container, t)
        : new CreateElementRequest(s.domain, container, t, ref);
    ICommand c = svc.getEditCommand(req);
    if (c == null || !c.canExecute()) {
      throw new IllegalArgumentException("cannot create " + typeId + " in " + ModelService.id(container));
    }
    ICommand all = c;
    if (name != null && !name.isEmpty()) {
      all = c.compose(new AbstractTransactionalCommand(s.domain, "name", null) {
        @Override
        protected CommandResult doExecuteWithResult(IProgressMonitor monitor, IAdaptable info) {
          if (req.getNewElement() instanceof NamedElement) {
            ((NamedElement) req.getNewElement()).setName(name);
          }
          return CommandResult.newOKCommandResult();
        }
      });
    }
    s.stack().execute(GMFtoEMFCommandWrapper.wrap(all));
    EObject o = req.getNewElement();
    if (o == null) {
      throw new IllegalStateException("creating " + typeId + " returned nothing");
    }
    return o;
  }

  /** /create?parent&type[&name][&role] → {created:[id], element, interactions}. */
  static Object createRoute(String di, String parent, String type, String name, String role) throws Exception {
    ModelService.Session s = ModelService.session(di);
    EObject container = ModelService.find(s, parent);
    ResourceOps.guard(s, container, "create elements in");
    EObject o = create(s, container, type, name, role);
    ChangeFeed.annotateTarget(ModelService.id(o));
    return Json.obj("created", List.of(ModelService.id(o)), "element", ModelService.item(s, o), "interactions",
        Ui.drainEvents());
  }
}
