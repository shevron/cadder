"""cadder studio: a local web app to browse a project's assemblies and parts in 3D
(``cadder studio``; RFC ``docs/rfc/studio.md`` §5).

The server (:mod:`cadder.studio.server`, FastAPI on 127.0.0.1) serves the front end built from
``cadder/studio-app/`` (``make studio``) and asks a build worker subprocess
(:mod:`cadder.studio.worker`) for the data: :mod:`cadder.studio.scene` encodes the object model
as JSON and meshes. Needs the ``studio`` extra.
"""
