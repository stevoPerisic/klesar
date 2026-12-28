class Klesar < Formula
  include Language::Python::Virtualenv

  desc "Track which feature commits were checked, reviewed, and submitted"
  homepage "https://github.com/stevoPerisic/klesar"
  url "https://github.com/stevoPerisic/klesar/archive/0426778ced19a35cf18c11e31f64d93b787da2e9.tar.gz"
  version "0.1.0"
  sha256 "fbe71b3366347787b60a6b0e311f1246eb7de55f4180fa076172d46dfe2286a2"
  license "MIT"

  depends_on "gh"
  depends_on "git"
  depends_on "python@3.14"

  resource "setuptools" do
    url "https://files.pythonhosted.org/packages/95/9c/c510029fc6ef33a6275cd2c5d3cecd6613dfd6aa401d57c54f1c18852ccf/setuptools-84.0.0-py3-none-any.whl"
    sha256 "51a52592b3b99e102b609654876bd65f19f999935166d1352678931132b0c670"
  end

  def install
    venv = virtualenv_create(libexec, "python3.14", system_site_packages: false)
    venv.pip_install resource("setuptools"), build_isolation: false
    venv.pip_install_and_link buildpath, build_isolation: false
  end

  test do
    assert_match "Verify and submit committed feature work", shell_output("#{bin}/klesar --help")
    assert_match "--dry-run", shell_output("#{bin}/klesar clean --help")
  end
end
