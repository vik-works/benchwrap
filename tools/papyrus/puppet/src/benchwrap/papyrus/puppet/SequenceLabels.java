// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import org.eclipse.draw2d.IFigure;
import org.eclipse.emf.common.notify.Notification;
import org.eclipse.emf.ecore.EcorePackage;
import org.eclipse.gmf.runtime.diagram.core.listener.DiagramEventBroker;
import org.eclipse.gmf.runtime.diagram.core.listener.NotificationListener;
import org.eclipse.gmf.runtime.diagram.ui.services.editpart.AbstractEditPartProvider;
import org.eclipse.gmf.runtime.draw2d.ui.figures.WrappingLabel;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.NotationPackage;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.CustomInteractionNameEditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.CustomMessageName2EditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.CustomMessageName3EditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.CustomMessageName4EditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.CustomMessageName5EditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.CustomMessageName6EditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.CustomMessageName7EditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.CustomMessageNameEditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.InteractionNameEditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.MessageAsyncNameEditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.MessageCreateNameEditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.MessageDeleteNameEditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.MessageFoundNameEditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.MessageLostNameEditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.MessageReplyNameEditPart;
import org.eclipse.papyrus.uml.diagram.sequence.edit.parts.MessageSyncNameEditPart;

/**
 * Sequence diagram labels (Papyrus' GMF sequence diagram):
 *
 * <ul>
 * <li>Message names that wrap to a width stored on their view, the same annotation as a transition's guard label (DB
 * InfraGO's EULYNX plugin's {@code com.eulynx.papyrus.statemachine.labels.labelWidth}/{@code width}, see
 * {@link WrapGuardLabelEditPart}) and the same token-boundary breaks ({@link ColouredLabel}: after blanks, before
 * {@code [}, after {@code /}, {@code )} or {@code ]}; a chunk too wide on its own between any two tokens). A message's
 * label figure is not the label edit part's own: the message's connection figure ({@code MessageFigure}) makes a
 * {@code PapyrusWrappingLabel} and hands it to the label edit part ({@code addFixedChild} → {@code setLabel}), and
 * Papyrus' label helper sets its text directly; so the edit part puts a {@link ColouredLabel} (plain: no references)
 * in that label's place (see {@link #adopt}). The label's model text, direct edit and the parser
 * are untouched). View types: {@code Message_SynchNameLabel}, {@code Message_AsynchNameLabel},
 * {@code Message_ReplyNameLabel}, {@code Message_CreateNameLabel}, {@code Message_DeleteNameLabel},
 * {@code Message_LostNameLabel}, {@code Message_FoundNameLabel}; each class subclasses the edit part Papyrus uses for
 * it ({@code CustomMessageName*EditPart}), so the message edit parts' {@code instanceof} checks still hold.</li>
 * <li>The Interaction's name in its frame tab as a SysML 1.6 diagram header: {@code sd [Interaction] <name>
 * [<diagram name>]} (the bracket left out when the diagram is named like its Interaction, the EULYNX scenarios'
 * names already end in their id). Only the drawn text: the notation and the Interaction's name are unchanged, so a
 * desktop Papyrus shows the plain name.</li>
 * </ul>
 * Registered through {@link Provider} (plugin.xml, priority Highest), for views on sequence diagrams only.
 */
public final class SequenceLabels {

  /** Notation type of Papyrus' GMF sequence diagram. */
  static final String SEQUENCE_DIAGRAM = "PapyrusUMLSequenceDiagram";

  private SequenceLabels() {
  }

  /**
   * The message's label figure as a {@link ColouredLabel} wrapping at the view's stored width: Papyrus' message figure
   * makes a plain {@code PapyrusWrappingLabel} for its name and hands it to the label edit part, and its label helper
   * ({@code StereotypedElementLabelHelper}, run by the message's {@code MessageLabelEditPolicy}) sets the text on that
   * figure directly, past the edit part. So the figure itself is replaced, in the message figure, at the same place
   * with the same layout constraint (and in {@code MessageFigure}'s own field, best effort), by a label that lays
   * the text out with the line breaks; whoever sets its text, it shows wrapped. Plain: no references.
   */
  static IFigure adopt(IFigure figure, View view) {
    if (!(figure instanceof WrappingLabel) || figure instanceof ColouredLabel) {
      if (figure instanceof ColouredLabel) {
        ((ColouredLabel) figure).setWrapWidth(WrapGuardLabelEditPart.width(view));
      }
      return figure;
    }
    WrappingLabel old = (WrappingLabel) figure;
    ColouredLabel l = new ColouredLabel();
    l.setText(old.getText());
    l.setTextWrap(old.isTextWrapOn());
    l.setAlignment(old.getAlignment());
    l.setTextJustification(old.getTextJustification());
    l.setTextAlignment(old.getTextAlignment());
    l.setTextPlacement(old.getTextPlacement());
    if (old.getLocalForegroundColor() != null) {
      l.setForegroundColor(old.getLocalForegroundColor());
    }
    if (old.getFont() != null) {
      l.setFont(old.getFont()); // MessageFigure gives its label a font of its own; the edit part's refreshFont follows
    }
    l.setWrapWidth(WrapGuardLabelEditPart.width(view));
    IFigure parent = old.getParent();
    if (parent != null) {
      int i = parent.getChildren().indexOf(old);
      Object c = parent.getLayoutManager() == null ? null : parent.getLayoutManager().getConstraint(old);
      parent.remove(old);
      parent.add(l, c, i);
      for (Class<?> k = parent.getClass(); k != null; k = k.getSuperclass()) {
        try {
          java.lang.reflect.Field f = k.getDeclaredField("messageLabelFigure");
          f.setAccessible(true);
          if (f.get(parent) == old) {
            f.set(parent, l);
          }
          break;
        } catch (NoSuchFieldException e) {
          // up the hierarchy
        } catch (ReflectiveOperationException | RuntimeException e) {
          break;
        }
      }
    }
    return l;
  }

  /** The wrap-width annotation replaced (LayoutOps): the label wraps at the new width. */
  static void widthChanged(Notification n, IFigure figure, View view) {
    if (n.getFeature() == EcorePackage.Literals.EMODEL_ELEMENT__EANNOTATIONS && figure instanceof ColouredLabel) {
      ((ColouredLabel) figure).setWrapWidth(WrapGuardLabelEditPart.width(view));
    }
  }

  /** The SysML header of an Interaction frame: {@code sd [Interaction] <name> [<diagram name>]}. */
  static String header(String name, View view) {
    if (name == null) {
      return null;
    }
    StringBuilder b = new StringBuilder("sd [Interaction] ").append(name.trim());
    Diagram d = view == null ? null : view.getDiagram();
    String dn = d == null ? null : d.getName();
    if (dn != null && !dn.isBlank() && !dn.trim().equals(name.trim())) {
      b.append(" [").append(dn).append(']');
    }
    return b.toString();
  }

  /** A synchronous call's name. */
  public static class Sync extends CustomMessageNameEditPart {
    public Sync(View view) {
      super(view);
    }

    @Override
    public void setLabel(IFigure figure) {
      super.setLabel(adopt(figure, (View) getModel()));
    }

    @Override
    protected void handleNotificationEvent(Notification n) {
      super.handleNotificationEvent(n);
      widthChanged(n, getFigure(), (View) getModel());
    }
  }

  /** An asynchronous message's (a signal's) name. */
  public static class Async extends CustomMessageName2EditPart {
    public Async(View view) {
      super(view);
    }

    @Override
    public void setLabel(IFigure figure) {
      super.setLabel(adopt(figure, (View) getModel()));
    }

    @Override
    protected void handleNotificationEvent(Notification n) {
      super.handleNotificationEvent(n);
      widthChanged(n, getFigure(), (View) getModel());
    }
  }

  /** A reply's name. */
  public static class Reply extends CustomMessageName3EditPart {
    public Reply(View view) {
      super(view);
    }

    @Override
    public void setLabel(IFigure figure) {
      super.setLabel(adopt(figure, (View) getModel()));
    }

    @Override
    protected void handleNotificationEvent(Notification n) {
      super.handleNotificationEvent(n);
      widthChanged(n, getFigure(), (View) getModel());
    }
  }

  /** A create message's name. */
  public static class Create extends CustomMessageName4EditPart {
    public Create(View view) {
      super(view);
    }

    @Override
    public void setLabel(IFigure figure) {
      super.setLabel(adopt(figure, (View) getModel()));
    }

    @Override
    protected void handleNotificationEvent(Notification n) {
      super.handleNotificationEvent(n);
      widthChanged(n, getFigure(), (View) getModel());
    }
  }

  /** A delete message's name. */
  public static class Delete extends CustomMessageName5EditPart {
    public Delete(View view) {
      super(view);
    }

    @Override
    public void setLabel(IFigure figure) {
      super.setLabel(adopt(figure, (View) getModel()));
    }

    @Override
    protected void handleNotificationEvent(Notification n) {
      super.handleNotificationEvent(n);
      widthChanged(n, getFigure(), (View) getModel());
    }
  }

  /** A lost message's name. */
  public static class Lost extends CustomMessageName6EditPart {
    public Lost(View view) {
      super(view);
    }

    @Override
    public void setLabel(IFigure figure) {
      super.setLabel(adopt(figure, (View) getModel()));
    }

    @Override
    protected void handleNotificationEvent(Notification n) {
      super.handleNotificationEvent(n);
      widthChanged(n, getFigure(), (View) getModel());
    }
  }

  /** A found message's name. */
  public static class Found extends CustomMessageName7EditPart {
    public Found(View view) {
      super(view);
    }

    @Override
    public void setLabel(IFigure figure) {
      super.setLabel(adopt(figure, (View) getModel()));
    }

    @Override
    protected void handleNotificationEvent(Notification n) {
      super.handleNotificationEvent(n);
      widthChanged(n, getFigure(), (View) getModel());
    }
  }

  /** The Interaction's name label as the frame's SysML header. */
  public static class InteractionHeader extends CustomInteractionNameEditPart {
    private final NotificationListener diagramListener = n -> {
      if (n.getFeature() == NotationPackage.Literals.DIAGRAM__NAME) {
        refreshLabel();
      }
    };
    private Diagram listened;

    public InteractionHeader(View view) {
      super(view);
    }

    @Override
    protected void setLabelTextHelper(IFigure figure, String text) {
      super.setLabelTextHelper(figure, header(text, (View) getModel()));
    }

    @Override
    public void activate() {
      super.activate();
      Diagram d = ((View) getModel()).getDiagram();
      if (d != null && getEditingDomain() != null) {
        listened = d;
        DiagramEventBroker.getInstance(getEditingDomain()).addNotificationListener(d, diagramListener);
      }
    }

    @Override
    public void deactivate() {
      if (listened != null) {
        DiagramEventBroker.getInstance(getEditingDomain()).removeNotificationListener(listened, diagramListener);
        listened = null;
      }
      super.deactivate();
    }
  }

  /** Supplies the classes above for their view types on sequence diagrams (plugin.xml). */
  public static class Provider extends AbstractEditPartProvider {
    @Override
    @SuppressWarnings("rawtypes")
    protected Class getNodeEditPartClass(View view) {
      Diagram d = view.getDiagram();
      if (d == null || !SEQUENCE_DIAGRAM.equals(d.getType()) || view.getType() == null) {
        return null;
      }
      switch (view.getType()) {
      case MessageSyncNameEditPart.VISUAL_ID:
        return Sync.class;
      case MessageAsyncNameEditPart.VISUAL_ID:
        return Async.class;
      case MessageReplyNameEditPart.VISUAL_ID:
        return Reply.class;
      case MessageCreateNameEditPart.VISUAL_ID:
        return Create.class;
      case MessageDeleteNameEditPart.VISUAL_ID:
        return Delete.class;
      case MessageLostNameEditPart.VISUAL_ID:
        return Lost.class;
      case MessageFoundNameEditPart.VISUAL_ID:
        return Found.class;
      case InteractionNameEditPart.VISUAL_ID:
        return InteractionHeader.class;
      default:
        return null;
      }
    }
  }
}
