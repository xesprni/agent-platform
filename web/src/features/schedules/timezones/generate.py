"""从本机 IANA tzdb 再生完整时区与兼容别名；不依赖浏览器的裁剪目录。"""
from pathlib import Path
from zoneinfo import available_timezones
import json


def main() -> None:
    """读取系统 tzdb 版本并写入同目录目录；版本变化应随生成结果一起评审。"""
    source = Path('/usr/share/zoneinfo')
    version_file = source / '+VERSION'
    if not version_file.exists():
        raise SystemExit('请在具有 /usr/share/zoneinfo/+VERSION 的系统生成，以保留来源版本。')
    # localtime/posixrules 是系统本机配置，不属于可迁移的 IANA 标识。
    excluded = {'localtime', 'posixrules'}
    identifiers = sorted(name for name in available_timezones()
                         if name not in excluded and not name.startswith(('posix/', 'right/')))
    if 'UTC' not in identifiers:
        raise SystemExit('时区来源缺少 UTC，拒绝生成不完整目录。')
    lines = [
        '/** IANA tzdb 完整标识与别名，来源 Python zoneinfo.available_timezones()。',
        ' * 系统目录 /usr/share/zoneinfo，使用同目录 generate.py 再生；勿手工删减别名。 */',
        'export class ScheduleTimezones {',
        f'  static readonly version = {json.dumps(version_file.read_text().strip())};',
        '  static readonly identifiers: readonly string[] = [',
        *[f'    {json.dumps(identifier)},' for identifier in identifiers],
        '  ];',
        '  static readonly options = ScheduleTimezones.identifiers.map((value) => ({',
        '    value,',
        '    label: value,',
        '  }));',
        '}',
        '',
    ]
    (Path(__file__).parent / 'catalog.ts').write_text('\n'.join(lines))


if __name__ == '__main__':
    main()
