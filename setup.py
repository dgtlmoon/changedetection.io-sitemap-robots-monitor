from setuptools import find_packages, setup

setup(
    name='changedetection.io-sitemap-robots-monitor',
    version='0.0.1',
    description='Sitemap monitor and robots.txt checker for changedetection.io: new, removed and moved pages, SEO problems and AI crawler access',
    long_description=open('README.md', encoding='utf-8').read(),
    long_description_content_type='text/markdown',
    author='Leigh Morresi and the changedetection.io contributors',
    url='https://changedetection.io/plugins',
    project_urls={
        'Source': 'https://github.com/dgtlmoon/changedetection.io-sitemap-robots-monitor',
        'Issues': 'https://github.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/issues',
        'changedetection.io': 'https://changedetection.io',
    },
    license='Apache-2.0',
    packages=find_packages(include=['changedetectionio_sitemap_robots_monitor*']),
    package_data={'changedetectionio_sitemap_robots_monitor': ['templates/*/*.html']},
    # changedetection.io itself is not listed, this is installed into it
    install_requires=['protego>=0.4.0'],  # robots.txt rules
    entry_points={'changedetectionio': ['sitemap_robots_monitor = changedetectionio_sitemap_robots_monitor.plugin']},
    python_requires='>=3.10',
    keywords='sitemap monitor, robots.txt monitor, robots.txt checker, sitemap checker, sitemap validator, seo monitoring, ai crawlers, gptbot, '
             'content monitoring, changedetection',
    classifiers=[
        'Development Status :: 4 - Beta',
        'Environment :: Web Environment',
        'Intended Audience :: End Users/Desktop',
        'Topic :: Internet :: WWW/HTTP :: Site Management',
        'Programming Language :: Python :: 3',
    ],
)
