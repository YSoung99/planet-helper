# Keep the established installer entry point and bundle identity on the QML UI.
from pathlib import Path
production = True
spec = Path(SPECPATH) / 'qml_proto' / 'PlanetHelperQML.spec'
exec(compile(spec.read_text(), str(spec), 'exec'))
