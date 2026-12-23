import mmap
import os
import subprocess
import sys
import unittest
from io import StringIO

try:
    import tracemalloc
except ImportError:     # PyPy doesn't have it
    tracemalloc = None

import lark
from lark import Lark, TextSlice, Tree, Token
from lark.exceptions import UnexpectedCharacters, UnexpectedToken
from lark.tools import standalone


GRAMMAR = r"""
    start: pair+
    pair: WORD "=" NUMBER
    WORD: /[a-z]+/
    NUMBER: /[0-9]+/
    %ignore /\s+/
"""


def _mmap(data, cls=mmap.mmap):
    m = cls(-1, len(data))
    m[:] = data
    return m


def _positions(tree):
    return [(t, t.line, t.column, t.start_pos, t.end_line, t.end_column, t.end_pos)
            for t in tree.scan_values(lambda v: isinstance(v, Token))]


class TestMmap(unittest.TestCase):
    def _parsers(self, grammar=GRAMMAR, **kw):
        for lexer in ('basic', 'contextual'):
            yield Lark(grammar, parser='lalr', lexer=lexer, use_bytes=True, **kw)

    def test_parse_lines_and_columns(self):
        data = b"a=1\nbb = 22\n\n  c=\n3\n"
        for parser in self._parsers():
            with _mmap(data) as m:
                tree = parser.parse(m)
                self.assertEqual(tree, parser.parse(data))
                self.assertEqual(_positions(tree), _positions(parser.parse(data)))

    def test_text_slice(self):
        prefix = b"#\n" * 100000 + b"##"
        data = prefix + b"a=1\nb=2" + b"##"
        for parser in self._parsers():
            with _mmap(data) as m:
                tree = parser.parse(TextSlice(m, len(prefix), -2))
                self.assertEqual(_positions(tree), _positions(parser.parse(TextSlice(data, len(prefix), -2))))
                self.assertEqual(tree.children[0].children[0].line, 100001)
                self.assertEqual(tree.children[0].children[0].column, 3)

    def test_text_slice_methods(self):
        data = b"a\nb\nc\n" * 30000
        with _mmap(data) as m:
            for start, end in [(0, None), (3, -3), (5, 5)]:
                s = TextSlice(m, start, end)
                expected = TextSlice(data, start, end)
                for sub in (b"\n", b"a", b"\nb", b"z"):
                    self.assertEqual(s.count(sub), expected.count(sub), (start, end, sub))
            self.assertEqual(TextSlice(m, 0, None).rindex(b"a"), data.rindex(b"a"))
            self.assertRaises(ValueError, TextSlice(m, 0, None).rindex, b"z")

        # str keeps raising its own error
        with self.assertRaisesRegex(ValueError, "substring not found"):
            TextSlice("a", 0, None).rindex("z")

    def test_errors(self):
        cases = [(b"a=1\nb=$\nc=3", UnexpectedCharacters), (b"a=1\nb==\nc=3", UnexpectedToken)]
        for data, exc_type in cases:
            for parser in self._parsers():
                with _mmap(data) as m:
                    with self.assertRaises(exc_type) as expected:
                        parser.parse(data)
                    with self.assertRaises(exc_type) as cm:
                        parser.parse(m)
                    self.assertEqual((cm.exception.line, cm.exception.column), (2, 3))
                    self.assertEqual(str(cm.exception), str(expected.exception))
                    self.assertEqual(cm.exception.get_context(m), expected.exception.get_context(data))

    def test_on_error(self):
        for parser in self._parsers():
            with _mmap(b"a=1 $\nb=2") as m:
                tree = parser.parse(m, on_error=lambda e: True)
                self.assertEqual(tree, parser.parse(b"a=1\nb=2"))

    def test_scan(self):
        data = b"..\n.. a=1 b=2\n$$ c=3"
        for parser in self._parsers():
            with _mmap(data) as m:
                matches = list(parser.scan(m))
                self.assertEqual(matches, list(parser.scan(data)))
                self.assertEqual(len(matches), 2)

    def test_lex(self):
        parser = Lark(GRAMMAR, parser='lalr', lexer='basic', use_bytes=True)
        with _mmap(b"a=1") as m:
            self.assertEqual(list(parser.lex(m)), list(parser.lex(b"a=1")))

    def test_without_mmap_module(self):
        # Some platforms, such as WASI, have no mmap module. Lark and standalone parsers must still work there.
        code = '''if True:
            import sys
            sys.modules['mmap'] = None
            from io import StringIO
            from lark import Lark
            from lark.tools import standalone
            parser = Lark('start: "a"+', parser='lalr')
            parser.parse('aa')
            list(parser.scan('aa'))
            out = StringIO()
            standalone.gen_standalone(parser, out=out)
            context = {'__name__': 'sa'}
            exec(out.getvalue(), context)
            context['Lark_StandAlone']().parse('aa')
        '''
        root = os.path.dirname(os.path.dirname(os.path.abspath(lark.__file__)))
        subprocess.check_call([sys.executable, '-c', code], cwd=root)

    @unittest.skipIf(tracemalloc is None, "tracemalloc is not available")
    def test_does_not_copy_input(self):
        data = (b"#" * 99 + b"\n") * 40000 + b"a=1\n"
        start = len(data) - 4
        for parser in self._parsers():
            with _mmap(data) as m:
                tracemalloc.start()
                try:
                    parser.parse(TextSlice(m, start, None))
                    list(parser.scan(TextSlice(m, start, None)))
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
            self.assertLess(peak, len(data) // 4)

    def test_custom_lexer_receives_mmap_unchanged(self):
        from lark.lexer import Lexer

        received = []

        class CustomLexer(Lexer):
            def __init__(self, lexer_conf):
                pass

            def lex(self, data):
                received.append(data)
                yield Token('A', 'a')

        parser = Lark("start: A\n%declare A", parser='lalr', lexer=CustomLexer)
        with _mmap(b"a") as m:
            self.assertEqual(parser.parse(m), Tree('start', ['a']))
            self.assertIs(received[0], m)

    def test_standalone(self):
        code = StringIO()
        standalone.gen_standalone(Lark(GRAMMAR, parser='lalr', use_bytes=True), out=code)
        context = {'__doc__': None, '__name__': 'test_standalone'}
        exec(code.getvalue(), context)
        parser = context['Lark_StandAlone']()

        with _mmap(b"a=1\nb=2") as m:
            self.assertEqual(repr(parser.parse(m)), repr(parser.parse(b"a=1\nb=2")))
        with _mmap(b"a=1\nb=$") as m:
            with self.assertRaises(context['UnexpectedCharacters']) as cm:
                parser.parse(m)
            self.assertEqual(cm.exception.get_context(m), "b=$\n  ^\n")


if __name__ == '__main__':
    unittest.main()
