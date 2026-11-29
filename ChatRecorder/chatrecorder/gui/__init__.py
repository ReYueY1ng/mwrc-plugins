"""Flet viewer for ChatRecorder, loaded only by the ``gui`` extra.

This module stays free of ``flet`` imports: the Flet shell lives in
:mod:`chatrecorder.gui.app` and the DB wrapper in
:mod:`chatrecorder.gui.connection`, which the server half also uses.
"""
