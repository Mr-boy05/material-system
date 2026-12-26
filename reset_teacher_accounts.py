"""教师账号一键初始化脚本：用户名改为姓名全拼小写，初始密码统一为 123456（仅处理部门为「教师」的账号）。

用法（在项目根目录执行）：
  python reset_teacher_accounts.py           # 只预览新旧账号对照，不修改数据库
  python reset_teacher_accounts.py --apply   # 先自动备份数据库，再正式执行并生成 CSV 对照表
"""
import io
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main  # noqa: E402


def run():
    apply_now = '--apply' in sys.argv
    db_file = os.path.abspath(main.DATABASE_FILE)
    conn = sqlite3.connect(db_file, timeout=60)
    conn.row_factory = sqlite3.Row
    try:
        if not apply_now:
            items = main._teacher_pinyin_plan(conn)
            print('数据库：%s' % db_file)
            print('预览模式（未修改数据库）：共找到 %d 个教师账号' % len(items))
            for it in items:
                print('  %-8s  %s  ->  %s   （初始密码 123456）' % (it['real_name'], it['old_username'], it['new_username']))
            if items:
                print('\n确认无误后执行：python reset_teacher_accounts.py --apply')
            return
        res = main._teacher_pinyin_apply(conn)
        print('执行成功：已重置 %d 个教师账号，初始密码统一为 123456。' % res['count'])
        print('执行前数据库备份：%s' % res.get('backup_file', ''))
        print('服务器留存的 CSV 对照表：%s' % res.get('csv_file', ''))
        for it in res['items']:
            print('  %-8s  %s  ->  %s' % (it['real_name'], it['old_username'], it['new_username']))
    finally:
        conn.close()


if __name__ == '__main__':
    run()
