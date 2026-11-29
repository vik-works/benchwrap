// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.common.util.Enumerator;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.jface.viewers.StructuredSelection;
import org.eclipse.jface.viewers.StructuredViewer;
import org.eclipse.swt.SWT;
import org.eclipse.swt.widgets.Button;
import org.eclipse.swt.widgets.Composite;
import org.eclipse.swt.widgets.Control;
import org.eclipse.swt.widgets.Event;
import org.eclipse.swt.widgets.Shell;
import org.polarsys.capella.common.ui.toolkit.dialogs.SelectElementsDialog;
import org.polarsys.capella.common.ui.toolkit.dialogs.TransferTreeListDialog;
import org.polarsys.capella.common.ui.toolkit.viewers.data.AbstractData;
import org.polarsys.capella.common.ui.toolkit.viewers.transfer.TransferTreeListViewer;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * Answers known Capella dialogs instead of cancelling them. Today: the insert/remove TransferTreeListDialog
 * ("Selection Wizard"): elements listed in {@link HeadlessCallBack#show} move to the right (shown) side, those in
 * {@link HeadlessCallBack#hide} move to the left, then the real OK button is pressed so Capella applies the result.
 * Without show/hide the dialog is cancelled, but its choices are reported so a client can answer on the next call.
 */
final class CapellaDialogs {

  private CapellaDialogs() {
  }

  /** @return true if the dialog was handled (answered or cancelled with a report). UI thread only. */
  static boolean handle(Shell shell) {
    Object data = shell.getData();
    if (data instanceof SelectElementsDialog) {
      return select(shell, (SelectElementsDialog) data);
    }
    if (!(data instanceof TransferTreeListDialog)) {
      return false;
    }
    TransferTreeListViewer viewer = ((TransferTreeListDialog) data).getTransferViewer();
    AbstractData left = viewer.getLeftInput();
    AbstractData right = viewer.getRightInput();
    Map<String, Object> event = new LinkedHashMap<>();
    event.put("type", "dialog");
    event.put("dialog", "TransferTreeListDialog");
    event.put("title", shell.getText());
    event.put("available", describe(left));
    event.put("shown", describe(right));

    List<String> show = HeadlessCallBack.show;
    List<String> hide = HeadlessCallBack.hide;
    if (show.isEmpty() && hide.isEmpty()) {
      event.put("action", "closed (cancel): pass show=ids / hide=ids to answer");
      Ui.event(event);
      shell.close();
      return true;
    }
    // Act like the user: select in a viewer, press the transfer button, so Capella's own handlers keep its data
    // (elements + valid elements) consistent.
    List<String> moved = new ArrayList<>();
    moved.addAll(transfer(shell, viewer.getLeftViewer(), left, show, ">", "+"));
    moved.addAll(transfer(shell, viewer.getRightViewer(), right, hide, "<", "-"));
    event.put("moved", moved);
    Button ok = findButton(shell, "OK");
    if (ok == null) {
      event.put("action", "closed (cancel): OK button not found");
      Ui.event(event);
      shell.close();
      return true;
    }
    event.put("action", "answered (OK)");
    Ui.event(event);
    ok.notifyListeners(SWT.Selection, new Event());
    return true;
  }

  /**
   * Capella's selection dialogs ({@link SelectElementsDialog}, e.g. "select the functional exchange this sequence
   * message carries"): the elements listed in {@link HeadlessCallBack#pickIds} are selected in its viewer and the real
   * OK button is pressed, so the dialog's own result handling runs. Choices that are no model elements (the operator
   * names "Other Combined Fragment" offers, enumeration literals) are picked by name. Without pick= ids: cancelled, choices reported.
   */
  private static boolean select(Shell shell, SelectElementsDialog dialog) {
    Map<String, Object> event = new LinkedHashMap<>();
    event.put("type", "dialog");
    event.put("dialog", dialog.getClass().getSimpleName());
    event.put("title", shell.getText());
    StructuredViewer viewer;
    try {
      java.lang.reflect.Method gv = SelectElementsDialog.class.getDeclaredMethod("getViewer");
      gv.setAccessible(true);
      Object tlv = gv.invoke(dialog);
      viewer = (StructuredViewer) tlv.getClass().getMethod("getClientViewer").invoke(tlv);
    } catch (ReflectiveOperationException e) {
      event.put("action", "closed (cancel): viewer not reachable: " + e);
      Ui.event(event);
      shell.close();
      return true;
    }
    AbstractData input = viewer.getInput() instanceof AbstractData ? (AbstractData) viewer.getInput() : null;
    event.put("available", input == null ? List.of() : describe(input));
    List<String> ids = HeadlessCallBack.pickIds;
    List<Object> selected = new ArrayList<>();
    if (input != null) {
      for (Object o : input.getValidElements()) {
        if (o instanceof EObject && ids.contains(EcoreUtil.getID((EObject) o))) {
          selected.add(o);
        } else if (o instanceof Enumerator && ids.stream().anyMatch(i -> i.equalsIgnoreCase(((Enumerator) o).getLiteral())
            || i.equalsIgnoreCase(((Enumerator) o).getName()))
            || o instanceof String && ids.stream().anyMatch(i -> i.equalsIgnoreCase((String) o))) {
          selected.add(o); // e.g. "Other Combined Fragment": the operator kind ("OPT", "CRITICAL", ...), picked by name
        }
      }
    }
    Button ok = findButton(shell, "OK");
    if (selected.isEmpty() || ok == null) {
      event.put("action", ids.isEmpty() ? "closed (cancel): pass pick=ids to answer" : "closed (cancel): none of the pick= ids is offered");
      Ui.event(event);
      shell.close();
      return true;
    }
    viewer.setSelection(new StructuredSelection(selected), true);
    ok.setEnabled(true);
    event.put("picked", ids);
    event.put("action", "answered (OK)");
    Ui.event(event);
    ok.notifyListeners(SWT.Selection, new Event());
    return true;
  }

  private static List<String> transfer(Shell shell, StructuredViewer from, AbstractData data, List<String> ids,
      String buttonLabel, String sign) {
    List<Object> selected = new ArrayList<>();
    List<String> out = new ArrayList<>();
    for (Object o : data.getValidElements()) {
      if (o instanceof EObject && ids.contains(EcoreUtil.getID((EObject) o))) {
        selected.add(o);
        out.add(sign + EcoreUtil.getID((EObject) o));
      }
    }
    if (selected.isEmpty()) {
      return out;
    }
    from.setSelection(new StructuredSelection(selected), true);
    Button b = findButton(shell, buttonLabel);
    if (b == null) {
      throw new IllegalStateException("transfer button '" + buttonLabel + "' not found");
    }
    b.notifyListeners(SWT.Selection, new Event());
    return out;
  }

  private static List<Object> describe(AbstractData data) {
    List<Object> out = new ArrayList<>();
    for (Object o : data.getValidElements()) {
      if (o instanceof EObject) {
        EObject e = (EObject) o;
        out.add(Json.obj("id", EcoreUtil.getID(e), "name", DiagramOps.semanticName(e), "type", e.eClass().getName(),
            "icon", Icons.key(e)));
      } else if (o instanceof Enumerator) {
        Enumerator en = (Enumerator) o;
        out.add(Json.obj("id", en.getLiteral(), "name", en.getName(), "type", o.getClass().getSimpleName()));
      } else if (o instanceof String) {
        out.add(Json.obj("id", o, "name", o, "type", "String"));
      }
    }
    return out;
  }

  private static Button findButton(Control c, String label) {
    if (c instanceof Button && ((Button) c).getText().replace("&", "").equals(label)) {
      return (Button) c;
    }
    if (c instanceof Composite) {
      for (Control child : ((Composite) c).getChildren()) {
        Button b = findButton(child, label);
        if (b != null) {
          return b;
        }
      }
    }
    return null;
  }
}
