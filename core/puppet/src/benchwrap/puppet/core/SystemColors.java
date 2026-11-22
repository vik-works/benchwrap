// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.lang.reflect.Field;

import org.eclipse.swt.graphics.Color;
import org.eclipse.swt.graphics.Device;
import org.eclipse.swt.widgets.Display;

/**
 * Keeps SWT's shared standard colours alive. {@code Display.getSystemColor(SWT.COLOR_WHITE)} and its 15 siblings
 * are single objects owned by the device, but {@code Color.dispose()} on one of them still nulls its handle, and SWT
 * never recreates it. Some tool code does exactly that (seen in Capella 7.0.1: the explorer's "Add Capella Element"
 * actions), after which every new image GC starts from a null background ({@code Image.internal_new_GC} takes
 * {@code COLOR_WHITE}) and each diagram export fails with "gdkRGBA is null" until the process restarts.
 *
 * {@link #repair} puts a fresh colour with the same value back into any disposed slot. It is cheap (17 field reads)
 * and runs around every UI request; a repair is logged with the request that preceded it, so the culprit can be found.
 */
public final class SystemColors {
  private SystemColors() {
  }

  /** Device's standard colours, as SWT 3.123's Device.init creates them: field, red, green, blue, alpha */
  private static final Object[][] STANDARD = {
      {"COLOR_TRANSPARENT", 0xFF, 0xFF, 0xFF, 0}, {"COLOR_BLACK", 0, 0, 0, 255}, {"COLOR_DARK_RED", 0x80, 0, 0, 255},
      {"COLOR_DARK_GREEN", 0, 0x80, 0, 255}, {"COLOR_DARK_YELLOW", 0x80, 0x80, 0, 255},
      {"COLOR_DARK_BLUE", 0, 0, 0x80, 255}, {"COLOR_DARK_MAGENTA", 0x80, 0, 0x80, 255},
      {"COLOR_DARK_CYAN", 0, 0x80, 0x80, 255}, {"COLOR_GRAY", 0xC0, 0xC0, 0xC0, 255},
      {"COLOR_DARK_GRAY", 0x80, 0x80, 0x80, 255}, {"COLOR_RED", 0xFF, 0, 0, 255}, {"COLOR_GREEN", 0, 0xFF, 0, 255},
      {"COLOR_YELLOW", 0xFF, 0xFF, 0, 255}, {"COLOR_BLUE", 0, 0, 0xFF, 255}, {"COLOR_MAGENTA", 0xFF, 0, 0xFF, 255},
      {"COLOR_CYAN", 0, 0xFF, 0xFF, 255}, {"COLOR_WHITE", 0xFF, 0xFF, 0xFF, 255}};

  private static Field[] fields;
  private static boolean unavailable;

  /** Recreates any disposed standard colour; call on the UI thread. {@code after} names what ran before (for the log). */
  public static void repair(String after) {
    if (unavailable) {
      return;
    }
    Display display = Display.getCurrent();
    if (display == null || display.isDisposed()) {
      return;
    }
    try {
      if (fields == null) {
        Field[] f = new Field[STANDARD.length];
        for (int i = 0; i < STANDARD.length; i++) {
          f[i] = Device.class.getDeclaredField((String) STANDARD[i][0]);
          f[i].setAccessible(true);
        }
        fields = f;
      }
      StringBuilder fixed = null;
      for (int i = 0; i < STANDARD.length; i++) {
        Color c = (Color) fields[i].get(display);
        if (c == null || !c.isDisposed()) {
          continue; // null: the display is being disposed (Device.release); leave it alone
        }
        Object[] s = STANDARD[i];
        fields[i].set(display, new Color((int) s[1], (int) s[2], (int) s[3], (int) s[4]));
        fixed = (fixed == null ? new StringBuilder() : fixed.append(", ")).append(s[0]);
      }
      if (fixed != null) {
        Log.log("[puppet] recreated SWT standard colour(s) disposed by tool code (" + fixed + ") after " + after);
      }
    } catch (ReflectiveOperationException | RuntimeException e) {
      unavailable = true; // another SWT: no guard rather than a broken request
      Log.log("[puppet] SWT standard colour guard unavailable: " + e);
    }
  }
}
