from tyt.voice import Ctx, vet


def test_vet_keeps_good_rewrite():
    c = Ctx(line="Thank you. That's the 3rd of March, 1985?", must_keep="the 3rd of March, 1985")
    assert vet("Lovely, so that's the 3rd of March, 1985?", c) == "Lovely, so that's the 3rd of March, 1985?"


def test_vet_falls_back_on_rails():
    c = Ctx(line="Thank you. That's the 3rd of March, 1985?", must_keep="the 3rd of March, 1985")
    assert vet("So March third, eighty-five?", c) == c.line          # date not kept
    assert vet("Great job! That's the 3rd of March, 1985?", c) == c.line  # praise
    assert vet("", c) == c.line
    assert vet("word " * 40, c) == c.line
    d = Ctx(line="And your date of birth?")
    assert vet("No rush, just relax. Date of birth?", d) == d.line


def test_date_in_slashes_beside_the_read_back_falls_back_to_the_line():
    c = Ctx(line="Thank you. That's the 3rd of March, 1985?", must_keep="the 3rd of March, 1985")
    assert vet("Thank you, Daniel. That's the 03/03/1985, the 3rd of March, 1985, is it?", c) == c.line
