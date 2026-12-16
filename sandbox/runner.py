"""Runs INSIDE the container only: code arrives on stdin, JSON leaves on stdout."""
import base64, contextlib, io, json, sys, traceback


class Capped(io.StringIO):
    def write(self, text: str) -> int:
        super().write(text[:max(0, 20000 - self.tell())])
        return len(text)


output, images, ok = Capped(), [], True
code = sys.stdin.read()
with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
    try:
        exec(code, {"__name__": "__main__"})
        plt = sys.modules.get("matplotlib.pyplot")
        for number in plt.get_fignums()[:4] if plt else []:
            buffer = io.BytesIO()
            plt.figure(number).savefig(buffer, format="png")
            images.append(base64.b64encode(buffer.getvalue()).decode())
    except BaseException:
        ok = False
        traceback.print_exc(limit=-3)
sys.__stdout__.write(json.dumps({"ok": ok, "output": output.getvalue(), "images": images}))
