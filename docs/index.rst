.. include:: header.rst

Welcome to pdf2docx
====================================

:title:`pdf2docx` is a **Python** library
to extract data from **PDF** with PyMuPDF_, parse layout with rule, and
generate **docx** files with ``python-docx``.


This community fork is maintained by `Transmute <https://github.com/transmute-app/pdf2docx>`_.

----


.. image:: images/intro.png

.. toctree::
   :maxdepth: 2
   :caption: USER GUIDE

   installation
   quickstart
   techdoc
   license


.. toctree::
   :maxdepth: 2
   :caption: API DOCUMENTATION

   api/modules


Indices and tables
==================

* :ref:`genindex`
* :ref:`modindex`



.. include:: footer.rst

.. raw:: html

   <script>
   document.addEventListener('DOMContentLoaded', function() {
       const canonical = document.createElement('link');
       canonical.rel = 'canonical';
       canonical.href = 'https://pdf2docx.readthedocs.io';
       document.head.appendChild(canonical);
   });
   </script>


.. _PyMuPDF: https://pymupdf.io
