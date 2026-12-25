"""
The settings file of a tool that runs without QGIS (core/job_tools.py:
定期照合, 観測記録の取り込み): read from --config (a path or an http(s)
URL; else the one shipped in the plugin's folder), and what every request
of the run follows from it set (the time zones of the services' dates, who
edits: `editTracking`, or --editor).

Apart from core/job_tools.py, which the kernel keeps: the settings are read
by core/config.py, which knows every feature.
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import ssl
from dataclasses import replace
from typing import Optional

from . import classification, config_links, edit_stamp, time_zone
from .config import PluginConfig, parse_config_text, read_config_file
from .esri import EsriError
from .job_tools import USER_AGENT, UsageError, bundled_config, get_text


def read_settings(args: argparse.Namespace, context: Optional[ssl.SSLContext], log: logging.Logger,
                  agent: str = USER_AGENT) -> Optional[PluginConfig]:
    """
    The settings of a run (its problems said in the log), with the time
    zones and who edits set; None when a file at a URL cannot be read (exit
    code 1: it may be there next time). UsageError when there is none.
    """
    source = args.config or bundled_config()
    if not source:
        raise UsageError("設定ファイルを --config で指定（プラグインのフォルダに config.json もなし）")
    if re.match(r"^https?://", source, re.IGNORECASE):
        try:
            text = get_text(source, context, agent=agent)
        except EsriError as error:
            log.info(f"失敗: 設定ファイルは読み込み不可（{error}）")
            return None
        config, problems = parse_config_text(text)
    else:
        if not os.path.isfile(source):
            raise UsageError(f"設定ファイルなし（{source}）")
        config, problems = read_config_file(source)
    if problems:
        log.info(f"注意: 設定ファイルの問題 {len(problems)} 件（{problems[0]}{' ほか' if len(problems) > 1 else ''}）")
    use_settings(config, getattr(args, "editor", ""))
    return config


def use_settings(config: PluginConfig, editor: str = "") -> None:
    """What every request of a run follows from the settings: the time zones of the services' dates, who edits (`editTracking`, else `editor`), the 機密区分."""
    classification.use(config.classification)
    time_zone.set_rules(config.time_zones)
    config_links.use(config)
    tracking = config.edit_tracking
    if editor:
        tracking = replace(tracking, user=editor)
    edit_stamp.set_tracking(tracking)
