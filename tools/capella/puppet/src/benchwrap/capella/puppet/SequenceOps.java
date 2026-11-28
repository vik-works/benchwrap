// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.common.command.CompoundCommand;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.DDiagramElement;
import org.eclipse.sirius.diagram.DDiagramElementContainer;
import org.eclipse.sirius.diagram.DNode;
import org.eclipse.sirius.diagram.EdgeTarget;
import org.eclipse.sirius.diagram.description.tool.ContainerCreationDescription;
import org.eclipse.sirius.diagram.sequence.SequenceDDiagram;
import org.eclipse.sirius.diagram.sequence.business.internal.operation.RefreshSemanticOrderingsOperation;
import org.eclipse.sirius.diagram.sequence.description.tool.CombinedFragmentCreationTool;
import org.eclipse.sirius.diagram.sequence.description.tool.InteractionUseCreationTool;
import org.eclipse.sirius.diagram.sequence.description.tool.MessageCreationTool;
import org.eclipse.sirius.diagram.sequence.description.tool.OperandCreationTool;
import org.eclipse.sirius.diagram.sequence.description.tool.StateCreationTool;
import org.eclipse.sirius.diagram.sequence.internal.tool.command.builders.FrameCreationCommandBuilder;
import org.eclipse.sirius.diagram.sequence.internal.tool.command.builders.MessageCreationCommandBuilder;
import org.eclipse.sirius.diagram.sequence.internal.tool.command.builders.OperandCreationCommandBuilder;
import org.eclipse.sirius.diagram.sequence.internal.tool.command.builders.StateCreationCommandBuilder;
import org.eclipse.sirius.diagram.sequence.ordering.CompoundEventEnd;
import org.eclipse.sirius.diagram.sequence.ordering.EventEnd;
import org.eclipse.sirius.diagram.sequence.ordering.SingleEventEnd;
import org.eclipse.sirius.viewpoint.SiriusPlugin; // Capella 5.1 (Sirius 6.5)
import org.eclipse.sirius.tools.internal.command.builders.CommandBuilder;
import org.eclipse.sirius.viewpoint.description.tool.AbstractToolDescription;

/**
 * Ordered tools on sequence diagrams (Capella scenarios): messages, combined fragments, interaction uses, operands,
 * state/mode and function fragments.
 * The desktop editor turns the height of a click into "after event end X" ({@code SequenceGraphicalHelper.getEndBefore})
 * and hands that to Sirius' ordered-element command builders; the generic tool factory has no such parameter, so the
 * tools' preconditions fail. Here the position is given semantically: {@code after=<id>} of a message, execution,
 * combined fragment (= after its end), interaction use, or operand (= inside it, at its top); without it the new
 * element goes after everything (append). {@code cover=<instance role ids>} chooses the lifelines a frame covers
 * (default: all). Selection dialogs the tools open (Capella's "select a functional exchange") are answered from
 * {@code pick=} by {@link CapellaDialogs}; the callback is the puppet's headless one.
 */
final class SequenceOps {

  /** Returned for tools this class does not handle: {@link DiagramOps#buildCommand} goes on as before. */
  static final Command NOT_HANDLED = new CompoundCommand("not a sequence tool");

  private SequenceOps() {
  }

  static Command build(Session s, DDiagram d, AbstractToolDescription t, Map<String, String> p) {
    if (!(d instanceof SequenceDDiagram)) {
      return NOT_HANDLED;
    }
    SequenceDDiagram sd = (SequenceDDiagram) d;
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    CommandBuilder builder;
    if (t instanceof MessageCreationTool) {
      DDiagramElement src = DiagramOps.element(d, DiagramOps.req(p, "source"));
      DDiagramElement tgt = DiagramOps.element(d, DiagramOps.req(p, "target"));
      if (!(src instanceof EdgeTarget) || !(tgt instanceof EdgeTarget)) {
        return null;
      }
      EventEnd before = endBefore(sd, p.get("after"), false);
      builder = new MessageCreationCommandBuilder((MessageCreationTool) t, (EdgeTarget) src, (EdgeTarget) tgt, before, before);
    } else if (t instanceof CombinedFragmentCreationTool || t instanceof InteractionUseCreationTool) {
      EventEnd before = endBefore(sd, p.get("after"), false);
      builder = new FrameCreationCommandBuilder((ContainerCreationDescription) t, d, before, before, coverage(sd, p.get("cover")));
    } else if (t instanceof OperandCreationTool) {
      DDiagramElement c = DiagramOps.element(d, DiagramOps.req(p, "container"));
      if (!(c instanceof DDiagramElementContainer)) {
        return null;
      }
      // default: a new last operand, i.e. just before the end of the combined fragment
      EventEnd before = p.get("after") != null ? endBefore(sd, p.get("after"), false) : endBefore(sd, EcoreUtil.getID(c.getTarget()), true);
      builder = new OperandCreationCommandBuilder((OperandCreationTool) t, (DDiagramElementContainer) c, before, before);
    } else if (t instanceof StateCreationTool) {
      // a state/mode or function fragment on a lifeline or execution (container = its view)
      DDiagramElement c = DiagramOps.element(d, DiagramOps.req(p, "container"));
      if (!(c instanceof DNode)) {
        return null;
      }
      EventEnd before = endBefore(sd, p.get("after"), false);
      builder = new StateCreationCommandBuilder((StateCreationTool) t, (DNode) c, before, before);
    } else {
      return NOT_HANDLED;
    }
    builder.init(SiriusPlugin.getDefault().getModelAccessorRegistry().getModelAccessor(d), domain, DiagramOps.CALLBACK);
    Command create = builder.buildCommand();
    if (create == null || !create.canExecute()) {
      return create;
    }
    // what the editor appends (SequenceEditPartsOperations.buildCreateEdgeCommand): semantic orderings follow the model
    CompoundCommand cc = new CompoundCommand(create.getLabel());
    cc.append(create);
    cc.append(new RecordingCommand(domain, "puppet: sequence orderings") {
      @Override
      protected void doExecute() {
        new RefreshSemanticOrderingsOperation(sd).execute();
      }
    });
    return cc;
  }

  /**
   * The event end the new element follows. {@code after} absent: the last end (append). A message, execution,
   * combined fragment or interaction use: its last end. An operand: its first end (the new element goes inside it).
   * {@code beforeLastOf}: the end just before the last end of {@code after} (a new last operand of a fragment).
   */
  static EventEnd endBefore(SequenceDDiagram sd, String after, boolean beforeLastOf) {
    List<EventEnd> ends = sd.getGraphicalOrdering().getEventEnds();
    if (ends.isEmpty()) {
      return null;
    }
    if (after == null || after.isEmpty()) {
      return ends.get(ends.size() - 1);
    }
    if ("start".equals(after)) {
      return null;
    }
    int first = -1;
    int last = -1;
    boolean operand = false;
    for (int i = 0; i < ends.size(); i++) {
      for (EObject ev : events(ends.get(i))) {
        if (ev != null && after.equals(EcoreUtil.getID(ev))) {
          operand |= ev.eClass().getName().equals("InteractionOperand");
          first = first < 0 ? i : first;
          last = i;
        }
      }
      EObject se = ends.get(i).getSemanticEnd();
      if (se != null && after.equals(EcoreUtil.getID(se))) {
        operand |= se.eClass().getName().equals("InteractionOperand");
        first = first < 0 ? i : first;
        last = i;
      }
    }
    if (first < 0) {
      throw new IllegalArgumentException("after: no event " + after + " on this scenario");
    }
    if (beforeLastOf) {
      return last > 0 ? ends.get(last - 1) : null;
    }
    return ends.get(operand ? first : last);
  }

  private static List<EObject> events(EventEnd e) {
    List<EObject> out = new ArrayList<>();
    if (e instanceof SingleEventEnd) {
      out.add(((SingleEventEnd) e).getSemanticEvent());
    } else if (e instanceof CompoundEventEnd) {
      for (SingleEventEnd x : ((CompoundEventEnd) e).getEventEnds()) {
        out.add(x.getSemanticEvent());
      }
    }
    return out;
  }

  /** The semantic elements of the covered lifelines (Capella: instance roles): {@code cover} ids, default all. */
  private static List<EObject> coverage(SequenceDDiagram sd, String cover) {
    List<String> ids = cover == null || cover.isEmpty() ? null : List.of(cover.split(","));
    List<EObject> out = new ArrayList<>();
    for (EObject ir : sd.getInstanceRoleSemanticOrdering().getSemanticInstanceRoles()) {
      if (ids == null || ids.contains(EcoreUtil.getID(ir))) {
        out.add(ir);
      }
    }
    return out;
  }
}
