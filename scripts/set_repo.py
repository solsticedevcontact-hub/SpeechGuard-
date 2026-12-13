"""بيستبدل OWNER باسم حسابك على GitHub في README والموقع:  python scripts/set_repo.py اسم_حسابك [اسم_المستودع]"""
import pathlib
import sys

if len(sys.argv) < 2:
    sys.exit("الاستخدام: python scripts/set_repo.py OWNER [REPO]")
owner, repo = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "SpeechGuard")
root = pathlib.Path(__file__).resolve().parent.parent
for f in [root / "README.md", root / "CONTRIBUTING.md", root / "docs" / "index.html"]:
    t = f.read_text(encoding="utf-8")
    t = t.replace("OWNER/SpeechGuard", f"{owner}/{repo}").replace('owner:"OWNER",repo:"SpeechGuard"', f'owner:"{owner}",repo:"{repo}"')
    f.write_text(t, encoding="utf-8")
    print("updated", f.relative_to(root))
