"""Запуск: python main.py  (окно)  или  python main.py --help (командная строка)."""
import sys

if __name__ == "__main__":
    if len(sys.argv) > 1:
        from rukopis.cli import main
    else:
        from rukopis.gui import main
    main()
