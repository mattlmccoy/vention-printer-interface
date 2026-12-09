/** What the operator's PC sees of its USB cameras (GET /api/vision/usb-health, Windows only).
 *  When Windows itself can't read the cameras (USB error code 43), no browser permission can help,
 *  so the camera prompt shows this instead of "check the USB connection / privacy settings". */
export type UsbHealth =
  | { supported: false }
  | {
      supported: true;
      state: "ok" | "partial" | "usb_failed" | "missing" | "unknown";
      message: string | null;
      present?: number;
      failed?: { id: string; name: string; code: number; location?: string | null }[];
      last_seen?: string | null;
      error?: string;
    };

const SHOW = new Set(["partial", "usb_failed", "missing"]);

/** The operator's USB finding, when it explains a missing camera; null otherwise. */
export function usbHealthNote(h: UsbHealth | null): string | null {
  if (!h || !h.supported || !SHOW.has(h.state)) return null;
  return h.message || null;
}
