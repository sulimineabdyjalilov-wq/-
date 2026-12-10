"""Командная строка: python main.py <команда> ...

  copy       тетрадь (фото/сканы/PDF, папка) -> SVG по чернилам, без распознавания
  template   создать листы шаблона
  import     загрузить заполненные листы шаблона
  render     текст/файл -> страницы тетради SVG
"""
import argparse
import os

from .profile import Profile


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rukopis", description="Тетрадь ↔ SVG вашим почерком")
    sub = ap.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("copy", aliases=["vectorize"], help="тетрадь -> SVG по чернилам")
    v.add_argument("inputs", nargs="+", help="фото, PDF или папки")
    v.add_argument("-o", "--out", default="копия_тетради")
    v.add_argument("--mode", default="exact", choices=["exact", "vector"],
                   help="exact — точная копия чернил; vector — контуры")
    v.add_argument("--sens", type=float, default=0.5)
    v.add_argument("--keep-lines", action="store_true", help="не удалять клетку")
    v.add_argument("--no-flatten", action="store_true", help="не выпрямлять лист")
    v.add_argument("--color", default=None, help="один цвет, напр. #1b2a80 (по умолчанию — как на фото)")
    v.add_argument("--background", default="none", choices=["none", "white", "grid"])
    v.add_argument("--cell", type=float, default=5.0, help="размер клетки, мм")
    v.add_argument("--pdf", action="store_true", help="ещё общий PDF")

    t = sub.add_parser("template", help="создать шаблон для печати")
    t.add_argument("-p", "--profile", default="почерк")
    t.add_argument("-o", "--out", default="шаблон")
    t.add_argument("--chars", default=None, help="свои символы (по умолчанию рус. + цифры + знаки)")
    t.add_argument("--variants", type=int, default=3)
    t.add_argument("--extra", default="", help="слоги/связки через пробел")

    i = sub.add_parser("import", help="загрузить заполненные листы")
    i.add_argument("scans", nargs="+")
    i.add_argument("-p", "--profile", default="почерк")
    i.add_argument("--sens", type=float, default=0.5)

    r = sub.add_parser("render", help="текст -> тетрадь SVG")
    r.add_argument("input", help="файл .txt/.docx/.pdf или '-' для текста из --text")
    r.add_argument("-p", "--profile", default="почерк")
    r.add_argument("-o", "--out", default="тетрадь")
    r.add_argument("--text", default=None)
    r.add_argument("--paper", default="клетка", choices=["клетка", "линейка", "чистый"])
    r.add_argument("--size", type=float, default=3.0, help="высота строчных, мм")
    r.add_argument("--messiness", type=float, default=1.0)
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--no-paper", action="store_true", help="в SVG только текст")
    r.add_argument("--png", action="store_true")

    a = ap.parse_args(argv)

    if a.cmd in ("copy", "vectorize"):
        from .copier import copy_notebook, collect_files, CopyOptions
        o = CopyOptions(flatten=not a.no_flatten, remove_lines=not a.keep_lines, sensitivity=a.sens,
                        mode=a.mode, color_mode="fixed" if a.color else "original",
                        fixed_color=a.color or "#1b2a80", background=a.background, cell_mm=a.cell)
        copy_notebook(collect_files(a.inputs), a.out, o, make_pdf=a.pdf,
                      progress=lambda i, n, t: print(t))

    elif a.cmd == "template":
        from .template import generate_template, CHARSETS, DEFAULT_SETS
        chars = a.chars or "".join(CHARSETS[n] for n in DEFAULT_SETS)
        for p in generate_template(a.profile, a.out, chars, a.variants, a.extra.split()):
            print("✔", p)

    elif a.cmd == "import":
        from .template import import_template_scan
        prof = Profile(a.profile)
        n = sum(import_template_scan(s, prof, a.sens) for s in a.scans)
        prof.save()
        print(f"Добавлено образцов: {n}")

    elif a.cmd == "render":
        from .render import Renderer, Settings, page_to_svg, page_to_image
        from .textio import read_text
        text = a.text if a.input == "-" else read_text(a.input)
        prof = Profile(a.profile)
        if not prof.glyphs:
            raise SystemExit("Почерк пустой: сначала template + import (или разметка в окне).")
        st = Settings(paper=a.paper, xheight=a.size, messiness=a.messiness, seed=a.seed,
                      draw_paper=not a.no_paper)
        r = Renderer(prof, st)
        pages = r.render(text)
        os.makedirs(a.out, exist_ok=True)
        for k, pg in enumerate(pages, 1):
            with open(os.path.join(a.out, f"страница_{k:03d}.svg"), "w", encoding="utf-8") as fh:
                fh.write(page_to_svg(pg))
            if a.png:
                page_to_image(pg, 300 / 25.4).save(os.path.join(a.out, f"страница_{k:03d}.png"))
        print(f"✔ страниц: {len(pages)} -> {a.out}")
        if r.missing:
            print("Нет в почерке:", " ".join(sorted(r.missing)))


if __name__ == "__main__":
    main()
