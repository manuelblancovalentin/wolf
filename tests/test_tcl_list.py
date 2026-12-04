import unittest

from wolf.tcl_list import TclParseError, split_dict, split_list, to_number


class SplitListTests(unittest.TestCase):
    def test_bare_words_split_on_any_whitespace(self):
        self.assertEqual(split_list(" a  b\n\tc "), ["a", "b", "c"])

    def test_a_braced_word_keeps_nested_braces_verbatim(self):
        self.assertEqual(split_list("x {a {b c} d} y"), ["x", "a {b c} d", "y"])

    def test_an_empty_braced_word_is_an_empty_string(self):
        self.assertEqual(split_list("{} a"), ["", "a"])

    def test_a_quoted_word_applies_backslash_substitution(self):
        self.assertEqual(split_list('"a b\\"c" d'), ['a b"c', "d"])

    def test_a_backslash_in_a_bare_word_escapes_the_next_character(self):
        self.assertEqual(split_list("a\\ b c"), ["a b", "c"])

    def test_a_backslash_inside_braces_does_not_close_them(self):
        self.assertEqual(split_list("{a\\}b} c"), ["a\\}b", "c"])

    def test_unbalanced_braces_raise(self):
        with self.assertRaises(TclParseError):
            split_list("{a b")

    def test_characters_after_a_close_brace_raise(self):
        with self.assertRaises(TclParseError):
            split_list("{a}b")


class SplitDictTests(unittest.TestCase):
    def test_pairs_become_a_mapping_with_raw_values(self):
        self.assertEqual(split_dict("labels {1 2} series {s {values {3 4}}}"),
                         {"labels": "1 2", "series": "s {values {3 4}}"})

    def test_an_odd_word_count_raises(self):
        with self.assertRaises(TclParseError):
            split_dict("a b c")


class ToNumberTests(unittest.TestCase):
    def test_numbers_and_words(self):
        self.assertEqual(to_number("3"), 3)
        self.assertEqual(to_number("-0.0885"), -0.0885)
        self.assertEqual(to_number("0.120ns"), "0.120ns")


if __name__ == "__main__":
    unittest.main()
