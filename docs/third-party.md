# Third-party notices

The offline chart bundle in web/static/vendor/charts.js includes Chart.js 4.6.3, @kurkle/color 0.6.6, chartjs-adapter-date-fns 3.0.0 and date-fns 4.4.0. Their original MIT license texts are distributed beside the bundle.

To refresh in an isolated build directory, install those exact npm versions and esbuild 0.28.2. Create charts.js with the following content.

```js
import Chart from 'chart.js/auto';
import 'chartjs-adapter-date-fns';
window.Chart=Chart;
```

Run `npx --no-install esbuild charts.js --bundle --minify --outfile=dist/charts.js`. Review the dependency tree, copy the new bundle and license texts into the vendor directory and test with external browser requests blocked.

Python runtime versions and hashes are in web/requirements.txt. Development tools are locked in dev.lock. Docker builds install Linux packages from Debian repositories. Base image tags and operating system package revisions can change between builds.
