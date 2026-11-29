// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.Map;
import java.util.function.BiPredicate;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.DiagramPlugin;
import org.eclipse.sirius.ecore.extender.business.api.accessor.ModelAccessor;
import org.eclipse.sirius.ecore.extender.business.api.permission.IPermissionAuthority;
import org.eclipse.sirius.ext.base.Option;
import org.eclipse.sirius.table.business.api.helper.TableHelper;
import org.eclipse.sirius.table.metamodel.table.DCell;
import org.eclipse.sirius.table.metamodel.table.DLine;
import org.eclipse.sirius.table.metamodel.table.DTargetColumn;
import org.eclipse.sirius.tools.api.command.ui.UICallBack;
import org.eclipse.sirius.viewpoint.DRepresentation;
import org.eclipse.sirius.viewpoint.SiriusPlugin;
import org.eclipse.sirius.viewpoint.description.RepresentationDescription;
import org.eclipse.sirius.viewpoint.description.tool.AbstractToolDescription;
import org.polarsys.capella.common.ui.toolkit.browser.content.provider.factory.AbstractContentProviderFactory;
import org.polarsys.capella.core.data.interaction.AbstractCapability;
import org.polarsys.capella.core.ui.semantic.browser.content.provider.SemanticBrowserContentProviderFactory;

import benchwrap.puppet.core.NotAvailable;

/**
 * The Capella and Sirius APIs that differ between Capella generations, Capella 5.1 side (Sirius 6.5, Java 14). Its twin
 * for Capella 7 is tools/capella/puppet/src-7 (method by method, same contract); tools/capella/scripts/build.sh
 * compiles exactly one of them. Where 5.1 has no API for a feature, the route answers 501 ({@link NotAvailable}).
 */
final class Compat {

  /** The label of Sirius' sequence "refresh layout" command (an implementation detail, see DiagramOps#isOurs). */
  static final String SEQUENCE_REFRESH_LABEL = org.eclipse.sirius.diagram.sequence.Messages.RefreshLayoutCommand_commandName;

  private Compat() {
  }

  static void setUiCallback(UICallBack callback) {
    SiriusPlugin.getDefault().setUiCallback(callback);
  }

  static ModelAccessor modelAccessor(EObject o) {
    return SiriusPlugin.getDefault().getModelAccessorRegistry().getModelAccessor(o);
  }

  /** What the diagram editor does when it builds its palette (call inside a recording command). */
  static void updateTools(DDiagram d) {
    DiagramPlugin.getPlugin().getToolManagement(d).updateTools(true);
  }

  /**
   * Sirius 6.5 has no public precondition check that takes the editor's variables (source, target, edgeView, ...):
   * on 5.1 a reconnect tool is chosen by its mapping, reconnection kind and authorized ends only, its precondition
   * is not evaluated.
   */
  static boolean checkPrecondition(EObject semantic, AbstractToolDescription tool, Map<String, EObject> variables) {
    return true;
  }

  /** Whether the table editor would let the user edit this cross-table cell (Sirius 6.5's cell editing rule). */
  static BiPredicate<DLine, DTargetColumn> cellEditable(ModelAccessor accessor) {
    IPermissionAuthority authority = accessor.getPermissionAuthority();
    return (line, column) -> {
      Option<DCell> cell = TableHelper.getCell(line, column);
      if (cell.some()) {
        return authority.canEditInstance(cell.get().getTarget()) && TableHelper.canEditCrossTableCell(cell.get());
      }
      return authority.canEditInstance(line) && authority.canEditInstance(column)
          && TableHelper.canEditCrossTableCell(line, column);
    };
  }

  /** The Semantic Browser's content providers as Capella 5.1's view uses them. */
  static AbstractContentProviderFactory semanticBrowser() {
    return new SemanticBrowserContentProviderFactory();
  }

  /** Capella 5.1 has no command that creates a scenario together with its diagram. */
  static DRepresentation newScenario(Session s, String name, AbstractCapability cap, RepresentationDescription rd,
      String label) {
    throw new NotAvailable("creating a scenario is not available on Capella 5.1 (no Capella API for it there)");
  }
}
