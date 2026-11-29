// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.Map;
import java.util.function.BiPredicate;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.helper.task.TaskHelper;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.tools.api.DiagramPlugin;
import org.eclipse.sirius.ecore.extender.business.api.accessor.ModelAccessor;
import org.eclipse.sirius.table.business.api.helper.TableToolHelper;
import org.eclipse.sirius.table.metamodel.table.DLine;
import org.eclipse.sirius.table.metamodel.table.DTargetColumn;
import org.eclipse.sirius.tools.api.SiriusPlugin;
import org.eclipse.sirius.tools.api.command.ui.UICallBack;
import org.eclipse.sirius.viewpoint.DRepresentation;
import org.eclipse.sirius.viewpoint.description.RepresentationDescription;
import org.eclipse.sirius.viewpoint.description.tool.AbstractToolDescription;
import org.polarsys.capella.common.ui.toolkit.browser.content.provider.factory.AbstractContentProviderFactory;
import org.polarsys.capella.core.data.interaction.AbstractCapability;
import org.polarsys.capella.core.sirius.analysis.commands.NewScenarioRepresentationCommand;
import org.polarsys.capella.core.ui.semantic.browser.sirius.content.provider.SiriusSemanticBrowserContentProviderFactory;

/**
 * The Capella and Sirius APIs that differ between Capella generations, Capella 7 side (Sirius 7.4). Its twin for Capella
 * 5.1 (Sirius 6.5) is tools/capella/puppet/src-5; tools/capella/scripts/build.sh compiles exactly one of them, the one
 * matching the Capella it builds against. Everything else in the puppet is the same source for both.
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

  /** Whether the table editor would let the user edit this cross-table cell. */
  static BiPredicate<DLine, DTargetColumn> cellEditable(ModelAccessor accessor) {
    TableToolHelper tools = new TableToolHelper(accessor);
    return tools::canEdit;
  }

  /** The Semantic Browser's content providers, as its view builds them (diagrams included). */
  static AbstractContentProviderFactory semanticBrowser() {
    return new SiriusSemanticBrowserContentProviderFactory();
  }

  /**
   * A new Scenario in the capability and its diagram, with Capella's own command (as the desktop does). The
   * representation, or null if Capella created none.
   */
  static DRepresentation newScenario(Session s, String name, AbstractCapability cap, RepresentationDescription rd,
      String label) {
    NewScenarioRepresentationCommand cmd = new NewScenarioRepresentationCommand(name, cap, rd, s);
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    domain.getCommandStack().execute(new RecordingCommand(domain, label) {
      @Override
      protected void doExecute() {
        cmd.run();
      }
    });
    return cmd.getRepresentation();
  }
}
