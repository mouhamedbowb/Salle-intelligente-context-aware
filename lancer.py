"""
Lance les deux agents-widgets puis ouvre le tableau de bord.

    python lancer.py

Arrêt : Ctrl+C.
"""
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

RACINE = Path(__file__).resolve().parent
ONTOLOGIE = RACINE / "ontologie" / "salle_intelligente.owl"


def main():
    if not ONTOLOGIE.exists():
        subprocess.run([sys.executable, str(RACINE / "ontologie" / "generer_ontologie.py")],
                       check=True)

    processus = [
        subprocess.Popen([sys.executable, "-m", "agents.agent_contexte",
                          "--port", "5001", "--pair", "http://127.0.0.1:5002"], cwd=RACINE),
        subprocess.Popen([sys.executable, "-m", "agents.agent_services",
                          "--port", "5002", "--pair", "http://127.0.0.1:5001"], cwd=RACINE),
    ]
    time.sleep(2)
    url = "http://localhost:5001/tableau"
    print(f"\nTableau de bord : {url}\n(Ctrl+C pour arrêter)\n")
    webbrowser.open(url)
    try:
        while all(p.poll() is None for p in processus):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for p in processus:
            p.terminate()


if __name__ == "__main__":
    main()