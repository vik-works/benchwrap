// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

/** The puppet's console log (stdout, so it ends up in the container log). */
public final class Log {

  private Log() {
  }

  public static void log(String msg) {
    System.out.println("[puppet] " + msg);
    System.out.flush();
  }
}
