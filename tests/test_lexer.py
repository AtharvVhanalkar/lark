import re
from io import BytesIO, StringIO
from unittest import TestCase, main

from lark import Lark, Tree, TextSlice
from lark.tools import standalone


class TestLexer(TestCase):
    def setUp(self):
        pass

    def test_basic(self):
        p = Lark("""
            start: "a" "b" "c" "d"
            %ignore " "
        """)

        res = list(p.lex("abc cba dd"))
        assert res == list('abccbadd')

        res = list(p.lex("abc cba dd", dont_ignore=True))
        assert res == list('abc cba dd')

    def test_flag_order_is_deterministic(self):
        # Two or more flags on one terminal is the only case where order exists; the
        # other flag tests all use a single flag. Without sorting, the frozenset is
        # iterated in hash order and the regexp differs between processes.
        p = Lark('start: A+\nA: /x/imsu\n', parser='lalr')
        self.assertEqual([t.pattern.to_regexp() for t in p.terminals],
                         ['(?u:(?s:(?m:(?i:x))))'])

    def test_subset_lex(self):
        p = Lark("""
            start: "a" "b" "c" "d"
            %ignore " "
        """)

        res = list(p.lex(TextSlice("xxxabc cba ddxx", 3, -2)))
        assert res == list('abccbadd')

        res = list(p.lex(TextSlice("aaaabc cba dddd", 3, -2)))
        assert res == list('abccbadd')

    def test_numbered_references(self):
        # Joining terminals into one regexp renumbers their groups
        for regexp, text in [(r'(.)x\1', 'axa'),
                             (r'(a)(.)x\2', 'abxb'),
                             (r'(<)?a(?(1)>)', '<a>')]:
            for lexer in ('basic', 'contextual'):
                p = Lark('start: (A|B)+\nA: /%s/\nB: /(q)z/' % regexp, parser='lalr', lexer=lexer)
                self.assertEqual(p.parse('qz%sqz' % text).children, ['qz', text, 'qz'])

    def test_numbered_references_keep_priority_order(self):
        grammar = r"""
            start: (A|B|C)+
            A.3: "aaa"
            B.2: /(a)\1/
            C.1: /a+/
        """
        for lexer in ('basic', 'contextual'):
            p = Lark(grammar, parser='lalr', lexer=lexer)
            self.assertEqual([t.type for t in p.parse('aaaaaa').children], ['A', 'A'])
            self.assertEqual([t.type for t in p.parse('aaaaa').children], ['A', 'B'])
            self.assertEqual([t.type for t in p.parse('aaaa').children], ['A', 'C'])

    def test_numbered_references_options(self):
        grammar = r"""
            start: (NAME|KW|OTHER)+
            KW: "abab"
            NAME: /([a-z]{2})\1/
            OTHER: /[0-9]+/
            %ignore " "
        """
        def types(tree):
            return [t.type for t in tree.children]

        expected = ['KW', 'NAME', 'OTHER']
        p = Lark(grammar, parser='lalr')
        self.assertEqual(types(p.parse('abab cdcd 1')), expected)
        self.assertEqual([types(m.value) for m in p.scan('!! abab cdcd 1 !!')], [expected])

        f = BytesIO()
        p.save(f)
        f.seek(0)
        self.assertEqual(types(Lark.load(f).parse('abab cdcd 1')), expected)

        p = Lark(grammar, parser='lalr', use_bytes=True)
        self.assertEqual(types(p.parse(b'abab cdcd 1')), expected)

        p = Lark(grammar, parser='lalr', g_regex_flags=re.I)
        self.assertEqual(types(p.parse('ABab cdCD 1')), ['KW', 'NAME', 'OTHER'])

        code = StringIO()
        standalone.gen_standalone(Lark(grammar, parser='lalr'), out=code)
        context = {'__name__': 'test_standalone'}
        exec(code.getvalue(), context)
        self.assertEqual(types(context['Lark_StandAlone']().parse('abab cdcd 1')), expected)


if __name__ == '__main__':
    main()
