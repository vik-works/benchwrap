// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.Map;
import java.util.function.BiPredicate;

import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.dialect.DialectManager;
import org.eclipse.sirius.business.api.helper.task.TaskHelper;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.tools.api.DiagramPlugin;
import org.eclipse.sirius.ecore.extender.business.api.accessor.ModelAccessor;
import org.eclipse.sirius.ecore.extender.business.api.permission.IPermissionAuthority;
import org.eclipse.sirius.ext.base.Option;
import org.eclipse.sirius.table.business.api.helper.TableHelper;
import org.eclipse.sirius.table.metamodel.table.DCell;
import org.eclipse.sirius.table.metamodel.table.DLine;
import org.eclipse.sirius.table.metamodel.table.DTargetColumn;
import org.eclipse.sirius.tools.api.SiriusPlugin;
import org.eclipse.sirius.tools.api.command.ui.UICallBack;
import org.eclipse.sirius.viewpoint.DRepresentation;
import org.eclipse.sirius.viewpoint.description.RepresentationDescription;
import org.eclipse.sirius.viewpoint.description.tool.AbstractToolDescription;
import org.polarsys.capella.common.ui.toolkit.browser.content.provider.factory.AbstractContentProviderFactory;
import org.polarsys.capella.core.data.interaction.AbstractCapability;
import org.polarsys.capella.core.data.interaction.InteractionFactory;
import org.polarsys.capella.core.data.interaction.Scenario;
import org.polarsys.capella.core.ui.semantic.browser.content.provider.SemanticBrowserContentProviderFactory;

/**
 * The Capella and Sirius APIs that differ between Capella generations, Capella 6.0 side (Sirius 7.0, Java 17). Its twins
 * are tools/capella/puppet/src-7 (Sirius 7.4) and src-5 (Sirius 6.5); tools/capella/scripts/build.sh compiles exactly
 * one of them. Sirius 7.0 already has the Sirius 7.4 class locations and the precondition check; the table cell rule,
 * the semantic browser and new scenario are as Capella 6.0 itself has them.
 */
final class Compat {

  /** The label of Sirius' sequence "refresh layout" command (an implementation detail, see DiagramOps#isOurs). */
  static final String SEQUENCE_REFRESH_LABEL = org.eclipse.sirius.diagram.sequence.tool.internal.Messages.RefreshLayoutCommand_commandName;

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

  /** The tool's precondition with the given interpreter variables, as the diagram editor evaluates it. */
  static boolean checkPrecondition(EObject semantic, AbstractToolDescription tool, Map<String, EObject> variables) {
    return TaskHelper.checkPrecondition(semantic, tool, variables, false, false);
  }

  /** Whether the table editor would let the user edit this cross-table cell (Sirius 7.0 has no TableToolHelper yet). */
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

  /** The Semantic Browser's content providers as Capella 6.0's view uses them. */
  static AbstractContentProviderFactory semanticBrowser() {
    return new SemanticBrowserContentProviderFactory();
  }

  /**
   * A new Scenario in the capability and its diagram. Capella 6.0's own command for it is private to its UI action
   * (NewScenarioRepresentationAction), so this does what that command does: the scenario, then its representation.
   * The representation, or null if Sirius created none.
   */
  static DRepresentation newScenario(Session s, String name, AbstractCapability cap, RepresentationDescription rd,
      String label) {
    DRepresentation[] created = new DRepresentation[1];
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    domain.getCommandStack().execute(new RecordingCommand(domain, label) {
      @Override
      protected void doExecute() {
        Scenario scenario = InteractionFactory.eINSTANCE.createScenario();
        scenario.setName(name);
        cap.getOwnedScenarios().add(scenario);
        created[0] = DialectManager.INSTANCE.createRepresentation(name, scenario, rd, s, new NullProgressMonitor());
      }
    });
    return created[0];
  }
}
