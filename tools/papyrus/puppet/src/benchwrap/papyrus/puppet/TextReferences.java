// SPDX-FileCopyrightText: Copyright DB InfraGO AG and contributors
// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0
//
// Ref, load and store are adapted from DB InfraGO's EULYNX Papyrus plugin
// (https://github.com/dbinfrago/eulynx-papyrus-plugin,
// src/com/eulynx/papyrus/specification/richtext/TextReferences.java; Apache-2.0), so that both read and write the
// same annotation. Changed by vikworks: any EModelElement hosts it; store attaches a new annotation complete (one
// notification) and writes only the details that changed. names() and read() are ours.

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.Comparator;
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

  /** One reference: {@code length} characters from {@code start} are the name of the element at {@code uri}. */
  public static final class Ref {
    public final int start;
    public final int length;
    public final String uri;

    public Ref(int start, int length, String uri) {
      this.start = start;
      this.length = length;
      this.uri = uri;
    }
  }

  /**
   * The references of a host's text, as the plugin's {@code load} reads them: none when the annotation's text copy is
   * not the current text (edited elsewhere: stale), damaged lines skipped, sorted by start.
   */
  public static List<Ref> load(EObject host, String currentText) {
    List<Ref> out = new ArrayList<>();
    if (!(host instanceof EModelElement) || currentText == null) {
      return out;
    }
    EAnnotation a = ((EModelElement) host).getEAnnotation(SOURCE);
    if (a == null || !currentText.equals(a.getDetails().get("text"))) {
      return out;
    }
    String refs = a.getDetails().get("refs");
    if (refs == null || refs.isEmpty()) {
      return out;
    }
    for (String line : refs.split("\n")) {
      String[] p = line.split(":", 3);
      if (p.length == 3) {
        try {
          int start = Integer.parseInt(p[0]);
          int length = Integer.parseInt(p[1]);
          if (start >= 0 && length > 0 && start + length <= currentText.length()) {
            out.add(new Ref(start, length, p[2]));
          }
        } catch (NumberFormatException e) {
          // a damaged entry
        }
      }
    }
    out.sort(Comparator.comparingInt(r -> r.start));
    return out;
  }

  /**
   * Stores references for a text on its host in the plugin's format ({@code store}): details {@code text} and
   * {@code refs} (lines {@code start:length:uri}); no references removes the annotation. Call inside a command.
   */
  public static void store(EObject host, String text, List<Ref> refs) {
    if (!(host instanceof EModelElement)) {
      return;
    }
    EModelElement h = (EModelElement) host;
    EAnnotation a = h.getEAnnotation(SOURCE);
    if (refs == null || refs.isEmpty()) {
      if (a != null) {
        h.getEAnnotations().remove(a);
      }
      return;
    }
    StringBuilder enc = new StringBuilder();
    for (Ref r : refs) {
      if (enc.length() > 0) {
        enc.append('\n');
      }
      enc.append(r.start).append(':').append(r.length).append(':').append(r.uri);
    }
    if (a == null) {
      a = org.eclipse.emf.ecore.EcoreFactory.eINSTANCE.createEAnnotation();
      a.setSource(SOURCE);
      a.getDetails().put("text", text);
      a.getDetails().put("refs", enc.toString());
      h.getEAnnotations().add(a); // complete before it is attached: one notification for the labels
      return;
    }
    if (!text.equals(a.getDetails().get("text"))) {
      a.getDetails().put("text", text);
    }
    if (!enc.toString().equals(a.getDetails().get("refs"))) {
      a.getDetails().put("refs", enc.toString());
    }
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
