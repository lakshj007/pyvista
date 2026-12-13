"""Plot the measured full-frame, startup and peak-memory comparisons."""
from pathlib import Path
import json

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

root = Path(__file__).resolve().parent
raw = json.loads((root/'benchmark/results.json').read_text())
summary = json.loads((root/'summary.json').read_text())
sizes = ['small','medium','large']
labels = ['8k points','125k points','1M points']
fig, axes = plt.subplots(1,3,figsize=(14,4.8),layout='constrained')
colors = ['#5c6578','#008b83']
for j,(metric,title,unit) in enumerate([
    ('total','Full frame transition','Median milliseconds (log scale)'),
    ('startup','Time to first frame','Median milliseconds'),
    ('memory','Process peak RSS','Median MiB')]):
    for i,(mode,label) in enumerate([('inplace_copy','Retained full grid'),('surface_inplace','Reused surface')]):
        values=[]
        for size in sizes:
            group=[r for r in raw['runs'] if (r['config']['size'],r['config']['selection'],r['config']['mode'])==(size,'displayed',mode)]
            if metric=='total':
                value=np.median([row['total_ms'] for r in group for row in r['rows']['sequential']])
            elif metric=='startup':
                value=np.median([r['startup']['total_to_first_frame_ms'] for r in group])
            else:
                value=np.median([r['memory']['peak_rss_mib'] for r in group])
            values.append(value)
        bars=axes[j].bar(np.arange(3)+(i-.5)*.36, values, width=.34, color=colors[i], label=label)
        for bar,v in zip(bars,values):
            axes[j].annotate(f'{v:.1f}',(bar.get_x()+bar.get_width()/2,v),xytext=(0,4),textcoords='offset points',ha='center',fontsize=9)
    axes[j].set_title(title,fontweight='bold')
    axes[j].set_xticks(np.arange(3),labels)
    axes[j].set_ylabel(unit)
    axes[j].spines[['top','right']].set_visible(False)
    axes[j].set_axisbelow(True)
    axes[j].grid(axis='y',alpha=.18)
    if metric=='total':
        axes[j].set_yscale('log')
        axes[j].set_ylim(1,1300)
    else:
        axes[j].set_ylim(0,axes[j].get_ylim()[1]*1.15)
fig.suptitle('Fixed-mesh playback • VTK 9.7.2 / Apple M3\nTemperature only • OS-warm cache • three fresh-process repeats',fontsize=13)
handles,legendlabels=axes[0].get_legend_handles_labels()
fig.legend(handles,legendlabels,loc='outside lower center',ncol=2,frameon=False)
fig.savefig(root/'comparison.png',dpi=170)
