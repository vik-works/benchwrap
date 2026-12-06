// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

import org.eclipse.emf.common.util.TreeIterator;
import org.eclipse.emf.ecore.EAnnotation;
import org.eclipse.emf.ecore.EModelElement;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.uml2.uml.Trigger;

/**
 * The names a label's texts reference, read from DB InfraGO's EULYNX Papyrus plugin annotation
 * ({@code com.eulynx.papyrus.specification.richtext.TextReferences}, Apache-2.0): on each element holding a text (a
 * guard's specification, an effect, a ChangeEvent's change expression, a state's entry/exit/do behaviour) an
 * EAnnotation with source {@value #SOURCE}, detail {@code text} (the text) and detail {@code refs} (lines
 * {@code start:length:uri}, a range of {@code text} referencing the element at {@code uri}).
 *
 * <p>For a label the hosts are its element, everything it contains (a transition's guard and effect) and the events of
 * its triggers with their contents (a ChangeEvent's expression lives with the event, not the transition). The result
 * is the set of referenced substrings; {@link ColouredLabel} colours tokens equal to one of them, so it does not
 * depend on how Papyrus composes the label's text from these texts.
 */
public final class TextReferences {

  public static final String SOURCE = "com.eulynx.papyrus.statemachine.labels.textReferences";

  private TextReferences() {
  }

  /** The referenced names of a label's element, or null when none of its hosts carries the annotation. */
  public static Set<String> names(EObject element) {
    if (element == null) {
      return null;
    }
    List<EObject> hosts = new ArrayList<>();
    collect(element, hosts);
    Set<String> names = null;
    for (EObject h : hosts) {
      if (h instanceof Trigger && ((Trigger) h).getEvent() != null) {
        List<EObject> ev = new ArrayList<>();
        collect(((Trigger) h).getEvent(), ev);
        for (EObject e : ev) {
          names = read(e, names);
        }
      }
      names = read(h, names);
    }
    return names;
  }

  private static void collect(EObject root, List<EObject> out) {
    out.add(root);
    for (TreeIterator<EObject> it = root.eAllContents(); it.hasNext();) {
      EObject o = it.next();
      if (o instanceof EAnnotation) {
        it.prune();
      } else {
        out.add(o);
      }
    }
  }

  private static Set<String> read(EObject host, Set<String> names) {
    if (!(host instanceof EModelElement)) {
      return names;
    }
    EAnnotation a = ((EModelElement) host).getEAnnotation(SOURCE);
    if (a == null) {
      return names;
    }
    Set<String> out = names == null ? new LinkedHashSet<>() : names;
    String text = a.getDetails().get("text");
    String refs = a.getDetails().get("refs");
    if (text == null || refs == null) {
      return out;
    }
    for (String line : refs.split("\r?\n")) {
      String[] p = line.split(":", 3);
      if (p.length < 2) {
        continue;
      }
      try {
        int start = Integer.parseInt(p[0].trim());
        int end = start + Integer.parseInt(p[1].trim());
        if (start >= 0 && start < end && end <= text.length()) {
          out.add(text.substring(start, end));
        }
      } catch (NumberFormatException e) {
        // not a reference line
      }
    }
    return out;
  }
}
