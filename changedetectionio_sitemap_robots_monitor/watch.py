from changedetectionio.plugin_api import Watch as BaseWatch


class Watch(BaseWatch):
    def snapshot_to_diff_from(self, contents):
        """Without the CHANGES part, or the changes of last time show up as removed"""
        from .report import before_changes
        return before_changes(contents) if isinstance(contents, str) else contents
