// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.dialect.DialectManager;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.ecore.extender.business.api.accessor.ModelAccessor;
import org.eclipse.sirius.ext.base.Option;
import org.eclipse.sirius.table.business.api.helper.TableHelper;
import org.eclipse.sirius.table.metamodel.table.DCell;
import org.eclipse.sirius.table.metamodel.table.DColumn;
import org.eclipse.sirius.table.metamodel.table.DFeatureColumn;
import org.eclipse.sirius.table.metamodel.table.DLine;
import org.eclipse.sirius.table.metamodel.table.DTable;
import org.eclipse.sirius.table.metamodel.table.DTableElementStyle;
import org.eclipse.sirius.table.metamodel.table.DTargetColumn;
import org.eclipse.sirius.table.metamodel.table.LineContainer;
import org.eclipse.sirius.table.metamodel.table.description.CrossTableDescription;
import org.eclipse.sirius.table.metamodel.table.description.ElementColumnMapping;
import org.eclipse.sirius.table.metamodel.table.description.IntersectionMapping;
import org.eclipse.sirius.table.metamodel.table.description.LineMapping;
import org.eclipse.sirius.table.metamodel.table.description.TableDescription;
import org.eclipse.sirius.business.api.query.IdentifiedElementQuery;
import org.eclipse.sirius.common.tools.api.util.MessageTranslator;
import org.eclipse.sirius.table.tools.api.command.ITableCommandFactory;
import org.eclipse.sirius.table.tools.api.command.TableCommandFactoryService;
import org.eclipse.sirius.viewpoint.RGBValues;
import org.eclipse.sirius.viewpoint.SiriusPlugin; // Capella 5.1 (Sirius 6.5)

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/**
 * Sirius tables (Capella's matrices and edition tables) as data: columns, the line tree, cells with Capella's styles.
 * Cross-table cells are edited through the table's own cell tools, exactly as the table editor does: an empty cell runs
 * the intersection's create tool, a filled one its direct edit (Capella's matrices: "X" creates the trace, "" removes it).
 */
final class TableOps {

  private TableOps() {
  }

  private static final Map<String, Long> refreshedAt = new HashMap<>();

  static DTable table(Session s, String uid) {
    Object rep = ModelService.descriptor(s, uid).getRepresentation();
    if (!(rep instanceof DTable)) {
      throw new IllegalArgumentException("not a table: " + uid);
    }
    return (DTable) rep;
  }

  /** The editor refreshes a table when it opens it; we do it when the model changed since our last look. */
  private static void ensureFresh(Session s, DTable t) {
    Long at = refreshedAt.get(t.getUid());
    if (at == null || at < DiagramOps.changes) {
      TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
      domain.getCommandStack().execute(new RecordingCommand(domain, "puppet: refresh table") {
        @Override
        protected void doExecute() {
          DialectManager.INSTANCE.refresh(t, new NullProgressMonitor());
        }
      });
      refreshedAt.put(t.getUid(), DiagramOps.changes);
    }
  }

  static Object get(String aird, String uid) {
    Session s = ModelService.session(aird);
    DTable t = table(s, uid);
    ensureFresh(s, t);
    boolean cross = t.getDescription() instanceof CrossTableDescription;
    ModelAccessor accessor = SiriusPlugin.getDefault().getModelAccessorRegistry().getModelAccessor(t);
    TableToolHelper tools = new TableToolHelper(accessor);

    List<DColumn> cols = new ArrayList<>();
    List<Object> columns = new ArrayList<>();
    for (DColumn c : t.getColumns()) {
      if (!c.isVisible()) {
        continue;
      }
      cols.add(c);
      EObject tg = c instanceof DTargetColumn ? ((DTargetColumn) c).getTarget() : null;
      columns.add(Json.obj("uid", c.getUid(), "label", c.getLabel(), "width", c.getWidth(), "type", tg == null ? null : tg.eClass().getName(), "targetId",
          tg == null ? null : EcoreUtil.getID(tg), "feature",
          c instanceof DFeatureColumn ? ((DFeatureColumn) c).getFeatureName() : null, "bg", rgb(c.getCurrentStyle(), true)));
    }
    List<Object> lines = new ArrayList<>();
    int[] edits = { 0 };
    walk(t, null, 0, cols, cross, tools, lines, edits, cols.size() * countLines(t) <= 40_000);
    return Json.obj("uid", uid, "name", ModelService.descriptor(s, uid).getName(), "kind", cross ? "cross" : "edition",
        "description", t.getDescription().getName(), "hint", hint(t.getDescription()), "headerWidth", t.getHeaderColumnWidth(), "columns", columns,
        "lines", lines, "editableCells", edits[0]);
  }

  /**
   * What the lines, the columns and a mark are, from the table's own description: Capella titles its matrices
   * "Lines - Columns" (e.g. "System Functions - Operational Activities"); the mappings' domain classes back that up, and a
   * domain-based intersection names the element a mark stands for (e.g. a Component Realization, line → column).
   */
  private static Object hint(TableDescription d) {
    String title = MessageTranslator.INSTANCE.getMessage(d, new IdentifiedElementQuery(d).getLabel());
    if (title == null || title.isEmpty()) {
      title = d.getName();
    }
    String[] parts = title.split(" - ");
    List<String> lineTypes = new ArrayList<>();
    for (LineMapping m : d.getOwnedLineMappings()) {
      addType(lineTypes, m.getDomainClass());
      for (LineMapping sub : m.getAllSubLines()) {
        addType(lineTypes, sub.getDomainClass());
      }
    }
    List<String> colTypes = new ArrayList<>();
    List<Object> marks = new ArrayList<>();
    if (d instanceof CrossTableDescription) {
      CrossTableDescription x = (CrossTableDescription) d;
      for (ElementColumnMapping m : x.getOwnedColumnMappings()) {
        addType(colTypes, m.getDomainClass());
      }
      List<String> seen = new ArrayList<>();
      for (IntersectionMapping m : x.getIntersection()) {
        if (m.isUseDomainClass() && m.getDomainClass() != null && !m.getDomainClass().isEmpty()) {
          String what = words(m.getDomainClass());
          if (seen.contains(what)) {
            continue;
          }
          seen.add(what);
          String lf = m.getLineFinderExpression() == null ? "" : m.getLineFinderExpression();
          marks.add(Json.obj("what", what, "direction", lf.contains("source") ? "line → column"
              : lf.contains("target") ? "column → line" : null));
        }
      }
    }
    String doc = d.getEndUserDocumentation();
    return Json.obj("title", title, "lines", parts.length == 2 ? parts[0].trim() : null, "columns",
        parts.length == 2 ? parts[1].trim() : null, "lineTypes", lineTypes, "columnTypes", colTypes, "marks", marks, "doc",
        doc == null || doc.isBlank() ? null : doc.trim());
  }

  private static void addType(List<String> out, String domainClass) {
    if (domainClass != null && !domainClass.isEmpty()) {
      String w = words(domainClass);
      if (!out.contains(w)) {
        out.add(w);
      }
    }
  }

  /** "ctx::SystemComponent" / "fa.ComponentRealization" → "System Component" / "Component Realization" */
  private static String words(String domainClass) {
    String n = domainClass.replaceAll("^.*[:.]", "");
    return n.replaceAll("(?<=[a-z])(?=[A-Z])", " ");
  }

  private static int countLines(LineContainer c) {
    int n = 0;
    for (DLine l : c.getLines()) {
      n += 1 + countLines(l);
    }
    return n;
  }

  private static void walk(LineContainer c, String parent, int depth, List<DColumn> cols, boolean cross,
      TableToolHelper tools, List<Object> out, int[] edits, boolean checkEdits) {
    for (DLine l : c.getLines()) {
      if (!l.isVisible()) {
        continue;
      }
      EObject tg = l.getTarget();
      List<Object> cells = new ArrayList<>();
      for (int i = 0; i < cols.size(); i++) {
        DColumn col = cols.get(i);
        Option<DCell> oc = TableHelper.getCell(l, col);
        DCell cell = oc.some() ? oc.get() : null;
        boolean editable = false;
        if (checkEdits && cross && col instanceof DTargetColumn) {
          try {
            editable = tools.canEdit(l, (DTargetColumn) col);
          } catch (RuntimeException e) {
            editable = false;
          }
        }
        if (editable) {
          edits[0]++;
        }
        if (cell == null && !editable) {
          cells.add(null);
        } else {
          EObject ct = cell == null ? null : cell.getTarget();
          cells.add(Json.obj("label", cell == null ? null : cell.getLabel(), "uid", cell == null ? null : cell.getUid(),
              "targetId", ct == null ? null : EcoreUtil.getID(ct), "bg", cell == null ? null : rgb(cell.getCurrentStyle(), true),
              "fg", cell == null ? null : rgb(cell.getCurrentStyle(), false), "edit", editable ? true : null));
        }
      }
      out.add(Json.obj("uid", l.getUid(), "label", l.getLabel(), "parent", parent, "depth", depth, "children",
          !l.getLines().isEmpty(), "type", tg == null ? null : tg.eClass().getName(), "targetId", tg == null ? null : EcoreUtil.getID(tg), "bg", rgb(l.getCurrentStyle(), true),
          "cells", cells));
      walk(l, l.getUid(), depth + 1, cols, cross, tools, out, edits, checkEdits);
    }
  }

  private static String rgb(DTableElementStyle st, boolean bg) {
    RGBValues v = st == null ? null : bg ? st.getBackgroundColor() : st.getForegroundColor();
    if (v == null) {
      return null;
    }
    if (bg && v.getRed() == 255 && v.getGreen() == 255 && v.getBlue() == 255) {
      return null;
    }
    if (!bg && v.getRed() == 0 && v.getGreen() == 0 && v.getBlue() == 0) {
      return null;
    }
    return String.format("#%02x%02x%02x", v.getRed(), v.getGreen(), v.getBlue());
  }

  /** Edit one cross-table cell as the table editor does (create tool on an empty cell, direct edit on a filled one). */
  static Object setCell(String aird, String uid, String lineUid, String columnUid, String value) {
    Session s = ModelService.session(aird);
    DTable t = table(s, uid);
    DLine line = findLine(t, lineUid);
    DTargetColumn col = null;
    for (DColumn c : t.getColumns()) {
      if (c.getUid().equals(columnUid) && c instanceof DTargetColumn) {
        col = (DTargetColumn) c;
      }
    }
    if (line == null || col == null) {
      throw new IllegalArgumentException("no such cell");
    }
    ModelAccessor accessor = SiriusPlugin.getDefault().getModelAccessorRegistry().getModelAccessor(t);
    if (!new TableToolHelper(accessor).canEdit(line, col)) {
      throw new IllegalStateException("this cell is not editable");
    }
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    ITableCommandFactory f = TableCommandFactoryService.getInstance().getNewProvider().getCommandFactory(domain);
    f.setModelAccessor(accessor);
    f.setUserInterfaceCallBack(DiagramOps.CALLBACK);
    Option<DCell> oc = TableHelper.getCell(line, col);
    String before = oc.some() ? oc.get().getLabel() : null;
    Command cmd = oc.some() ? f.buildSetCellValueFromTool(oc.get(), value) : f.buildCreateCellFromTool(line, col, value);
    if (cmd == null || !cmd.canExecute()) {
      return Json.obj("executed", false);
    }
    domain.getCommandStack().execute(cmd);
    // Bring the table in line now, inside this request: clearing a cell only deletes the trace, the cell itself goes
    // with the next refresh. Done here, that change is part of this edit (and of what others are told); done by the
    // next read, it would be a read's side effect, which the change feed does not publish.
    domain.getCommandStack().execute(new RecordingCommand(domain, "puppet: refresh table") {
      @Override
      protected void doExecute() {
        DialectManager.INSTANCE.refresh(t, new NullProgressMonitor());
      }
    });
    DiagramOps.changes++;
    refreshedAt.put(t.getUid(), DiagramOps.changes);
    ChangeFeed.annotate("summary", (value == null || value.isEmpty() ? "Clear" : "Set “" + value + "” in") + " cell “"
        + line.getLabel() + "” × “" + col.getLabel() + "” of table “" + ModelService.descriptor(s, uid).getName() + "”"
        + (before != null && !before.isEmpty() && (value == null || value.isEmpty()) ? " (was “" + before + "”)" : ""));
    return Json.obj("executed", true, "interactions", Ui.drainEvents());
  }

  private static DLine findLine(LineContainer c, String uid) {
    for (DLine l : c.getLines()) {
      if (l.getUid().equals(uid)) {
        return l;
      }
      DLine f = findLine(l, uid);
      if (f != null) {
        return f;
      }
    }
    return null;
  }

  /** Capella 5.1 (Sirius 6.5) has no TableToolHelper: cells are reported read-only. */
  static final class TableToolHelper {
    TableToolHelper(ModelAccessor a) {
    }

    boolean canEdit(DLine l, DTargetColumn c) {
      return false;
    }
  }
}
