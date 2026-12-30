"""
The settings file of a tool that runs without QGIS (core/job_tools.py:
定期照合, 観測記録の取り込み): read from --config (a path or an http(s)
URL; else the one shipped in the plugin's folder), and what every request
of the run follows from it set (the time zones of the services' dates, who
edits: `editTracking`, or --editor). One that says the portal keeps the
settings (`configItem`, core/config_item.py) is followed as in QGIS: the
portal's newest version, else the copy of the last run, else the file itself.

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

from . import classification, config_links, edit_stamp, job_runs, time_zone
from .config import PluginConfig, parse_config_text, read_config_file
from .config_item import Copies, portal_for, take, wrong_answer
from .esri import EsriError
from .job_tools import (
    USER_AGENT, UsageError, bundled_config, credentials, default_folder, get_text, plugin_version, signed_client, signed_get, url_transport,
)

#: The folder of the portal's copies, in the tool's own folder.
COPIES = "portal_config"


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
        why = wrong_answer(text)
        if why:
            log.info(f"失敗: 設定ファイルは読み込み不可（{why}）")
            return None
        config, problems = parse_config_text(text)
    else:
        if not os.path.isfile(source):
            raise UsageError(f"設定ファイルなし（{source}）")
        config, problems = read_config_file(source)
    text = portal_text(config, source, args, context, log, agent)
    if text is not None:
        config, problems = parse_config_text(text)
    if problems:
        log.info(f"注意: 設定ファイルの問題 {len(problems)} 件（{problems[0]}{' ほか' if len(problems) > 1 else ''}）")
    use_settings(config, getattr(args, "editor", ""))
    return config


def portal_text(config: PluginConfig, source: str, args: argparse.Namespace, context: Optional[ssl.SSLContext],
                log: logging.Logger, agent: str = USER_AGENT) -> Optional[str]:
    """
    The settings the portal keeps, when the file read from `source` (`config`) names an item (`configItem`): the
    newest version, else the copy of a run before (the portal not answering stops nothing); None: work by the file itself.
    """
    link = config.config_item
    portal = portal_for(link, config.sign_in)
    copies = Copies(os.path.join(getattr(args, "folder", "") or default_folder(log.name.rsplit(".", 1)[-1]), COPIES))
    try:
        link = copies.remember(source, replace(link, portal=portal) if link is not None and portal else None)
    except OSError as error:
        log.info(f"注意: 設定ファイルの控えは書き込み不可（{error.strerror or error}）")
        return None
    if link is None or not link.item:
        return None
    signed = credentials(argparse.Namespace(user=getattr(args, "user", ""), credential=getattr(args, "credential", "")))
    try:
        client = signed_client(config, signed, context, url_transport(context, agent=agent), log)
        taken = take(copies, client.ask, signed_get(signed, context, agent=agent), link, plugin_version())
        if taken.why:
            log.info(f"注意: {taken.why}")
    except (EsriError, OSError) as error:
        log.info(f"注意: ポータルの設定ファイルは確認不可（{error}）")
    copy = copies.use()
    if copy is None:
        log.info("注意: ポータルの設定ファイルは未取得のため、手元の設定ファイルで実行")
        return None
    log.info(f"設定ファイル: ポータルの{copy.version.shown}")
    return copy.text


def use_settings(config: PluginConfig, editor: str = "") -> None:
    """
    What every request of a run follows from the settings: the time zones of the services' dates, who edits
    (`editTracking`, else `editor`), the 機密区分; and where its 最後の実行 is kept for all to see (`uptime.folder`).
    """
    classification.use(config.classification)
    time_zone.set_rules(config.time_zones)
    config_links.use(config)
    tracking = config.edit_tracking
    if editor:
        tracking = replace(tracking, user=editor)
    edit_stamp.set_tracking(tracking)
    job_runs.share(config.uptime.folder if config.uptime is not None else "")
