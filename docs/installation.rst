.. include:: header.rst

Installation
============

Install this fork in a new Python 3.10+ virtual environment::

  python -m pip install git+https://github.com/transmute-app/pdf2docx.git@main

For development, clone the repository and run this in the checkout::

  python -m pip install -e . -r requirements-dev.txt

Both upstream and this fork provide the same module and command.
Install only one of them per environment. To remove this fork::

  python -m pip uninstall transmute-pdf2docx

.. include:: footer.rst
