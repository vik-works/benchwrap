// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.List;
import java.util.Set;

import org.eclipse.core.resources.IFile;
import org.eclipse.emf.common.notify.AdapterFactory;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.edit.domain.EditingDomain;
import org.eclipse.sirius.business.api.migration.AirdResourceVersionMismatchException;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.common.tools.api.util.TreeItemWrapper;
import org.eclipse.sirius.tools.api.command.ui.UICallBack;
import org.eclipse.sirius.viewpoint.DRepresentation;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;
import org.eclipse.sirius.viewpoint.description.TypedVariable;
import org.eclipse.sirius.viewpoint.description.tool.SelectModelElementVariable;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * Answers every question Sirius tools would ask a human. Answers come from the current request ({@link #name},
 * {@link #pickIds}, {@link #confirm}); every question is recorded as an interaction event. No answer => cancel.
 */
final class HeadlessCallBack implements UICallBack {

  /** Per-call answers, set by the request handler on the UI thread before running a tool. */
  static String name;
  static List<String> pickIds = Collections.emptyList();
  static boolean confirm = true;
  /** Answers for Capella transfer (insert/remove) dialogs, see {@link CapellaDialogs}. */
  static List<String> show = Collections.emptyList();
  static List<String> hide = Collections.emptyList();

  static void reset() {
    name = null;
    pickIds = Collections.emptyList();
    confirm = true;
    show = Collections.emptyList();
    hide = Collections.emptyList();
  }

  private static void ask(String what, Object detail, Object answer) {
    Ui.event(Json.obj("type", "callback", "question", what, "detail", detail == null ? null : detail.toString(),
        "answer", answer == null ? "cancel" : String.valueOf(answer)));
  }

  private static List<EObject> pick(TreeItemWrapper root) {
    List<EObject> out = new ArrayList<>();
    if (pickIds.isEmpty()) {
      return out;
    }
    collect(root, out, 0);
    return out;
  }

  private static void collect(TreeItemWrapper item, List<EObject> out, int depth) {
    if (item == null || depth > 50) {
      return;
    }
    Object w = item.getWrappedObject();
    if (w instanceof EObject && pickIds.contains(EcoreUtil.getID((EObject) w))) {
      out.add((EObject) w);
    }
    for (TreeItemWrapper child : item.getChildren()) {
      collect(child, out, depth + 1);
    }
  }

  @Override
  public Collection<EObject> askForVariableValues(EObject model, SelectModelElementVariable variable)
      throws InterruptedException {
    ask("askForVariableValues", variable.getName(), null);
    throw new InterruptedException("no headless answer for variable " + variable.getName());
  }

  @Override
  public String askForDetailName(String defaultName) throws InterruptedException {
    String a = name != null ? name : defaultName;
    ask("askForDetailName", defaultName, a);
    return a;
  }

  @Override
  public String askForDetailName(String defaultName, String representationDescription) throws InterruptedException {
    return askForDetailName(defaultName);
  }

  @Override
  public String askForDetailName(String defaultName, String representationDescriptionName,
      String representationDescriptionDoc) throws InterruptedException {
    return askForDetailName(defaultName);
  }

  @Override
  public Collection<EObject> askForEObjects(String message, TreeItemWrapper input, AdapterFactory factory)
      throws InterruptedException {
    List<EObject> picked = pick(input);
    ask("askForEObjects", message, picked.isEmpty() ? null : ids(picked));
    if (picked.isEmpty()) {
      throw new InterruptedException("no pick= ids given for: " + message);
    }
    return picked;
  }

  @Override
  public EObject askForEObject(String message, TreeItemWrapper input, AdapterFactory factory)
      throws InterruptedException {
    List<EObject> picked = pick(input);
    ask("askForEObject", message, picked.isEmpty() ? null : ids(picked));
    if (picked.isEmpty()) {
      throw new InterruptedException("no pick= id given for: " + message);
    }
    return picked.get(0);
  }

  private static List<String> ids(List<EObject> objs) {
    List<String> out = new ArrayList<>();
    for (EObject o : objs) {
      out.add(EcoreUtil.getID(o));
    }
    return out;
  }

  @Override
  public boolean openEObjectsDialogMessage(Collection<EObject> objects, String title, String message) {
    ask("openEObjectsDialogMessage", title + ": " + message + " (" + objects.size() + " objects)", confirm);
    return confirm;
  }

  @Override
  public void openRepresentation(Session session, DRepresentation representation) {
    ask("openRepresentation", representation.getName(), "ignored");
  }

  @Override
  public Resource loadResource(EditingDomain domain, IFile file) {
    ask("loadResource", file, "ignored");
    return null;
  }

  @Override
  public boolean shouldReload(Resource resource) {
    ask("shouldReload", resource.getURI(), true);
    return true;
  }

  @Override
  public boolean shouldRemove(Resource resource) {
    ask("shouldRemove", resource.getURI(), false);
    return false;
  }

  @Override
  public boolean shouldClose(Session session, Resource resource) {
    ask("shouldClose", resource.getURI(), false);
    return false;
  }

  @Override
  public boolean shouldDeleteRepresentation(Set<DRepresentationDescriptor> descriptors) {
    ask("shouldDeleteRepresentation", descriptors.size() + " representations", confirm);
    return confirm;
  }

  @Override
  public String getSessionNameToDisplayWhileSaving(Session session) {
    return session.getID();
  }

  @Override
  public void openError(String title, String message) {
    ask("openError", title + ": " + message, "acknowledged");
  }

  @Override
  public List<String> askForTypedVariable(List<TypedVariable> typedVariableList, List<String> defaultValues)
      throws InterruptedException {
    ask("askForTypedVariable", defaultValues, defaultValues);
    return defaultValues;
  }

  @Override
  public boolean askSessionReopeningWithResourceVersionMismatch(AirdResourceVersionMismatchException e) {
    ask("askSessionReopeningWithResourceVersionMismatch", e.getMessage(), true);
    return true;
  }

  @Override
  public void askUserAndSaveMigratedSession(Session session) {
    ask("askUserAndSaveMigratedSession", session.getID(), "not saved");
  }

  @Override
  public boolean askUserToRefreshTheDiagram() {
    ask("askUserToRefreshTheDiagram", null, false);
    return false;
  }
}
