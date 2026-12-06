import { useEffect, useRef, useState } from "react";

/** Live camera tile. The source selector maps to enumerable video devices, so
    "front" / "rear" / "capture-card" pick real hardware rather than pretending. */
export function CameraPanel({ on, source, onClose }: { on: boolean; source: string; onClose: () => void }) {
  const video = useRef<HTMLVideoElement | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    const start = async () => {
      if (!on) return;
      try {
        if (!navigator.mediaDevices?.getUserMedia) {
          setError("camera needs https or localhost");
          return;
        }
        const devices = await navigator.mediaDevices.enumerateDevices();
        const cams = devices.filter((d) => d.kind === "videoinput");
        const idx = { front: 0, rear: 1, "capture-card": 2 }[source] ?? 0;
        const deviceId = cams[idx]?.deviceId ?? cams[0]?.deviceId;
        const s = await navigator.mediaDevices.getUserMedia({
          video: deviceId ? { deviceId: { exact: deviceId } } : true,
          audio: false,
        });
        if (cancelled) { s.getTracks().forEach((t) => t.stop()); return; }
        stream.current = s;
        if (video.current) {
          video.current.srcObject = s;
          await video.current.play().catch(() => {});
        }
        setError(cams.length ? "" : "no camera devices");
      } catch (e) {
        setError(e instanceof Error ? e.message : "camera unavailable");
      }
    };
    start();
    return () => {
      cancelled = true;
      stream.current?.getTracks().forEach((t) => t.stop());
      stream.current = null;
    };
  }, [on, source]);

  if (!on) return null;
  return (
    <section className="camera-tile" data-testid="camera">
      <header className="tile-head">
        <span className="tile-title mono">CAMERAFEED // {source.toUpperCase()}</span>
        <button className="rc-cancel" onClick={onClose}>CLOSE</button>
      </header>
      <video ref={video} muted playsInline className="camera-video" />
      {error && <p className="foot mono">camera: {error}</p>}
    </section>
  );
}
