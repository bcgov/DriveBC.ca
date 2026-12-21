import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('embla-carousel-react', () => ({
  default: () => [null, null],
}));

import ForecastCard from './ForecastCard';
import ForecastCarousel from './ForecastCarousel';

describe('forecast temperatures', () => {
  it('omits missing local high and low temperatures', () => {
    const markup = renderToStaticMarkup(
      <ForecastCarousel
        forecast_group={[
          { Period: 'Monday Afternoon', Code: '05', Text: 'Clearing skies.' },
          { Period: 'Monday Night', Code: '24', Low: -3, Text: 'Mostly clear.' },
        ]}
      />,
    );

    expect(markup).not.toContain('High of NaN');
    expect(markup).toContain('Low of -3');
    expect(markup.match(/forecast-temp-text/g)).toHaveLength(1);
  });

  it('omits a missing temperature from forecast cards', () => {
    const markup = renderToStaticMarkup(
      <ForecastCard
        forecast_group={[
          {
            Period: { TextForecastName: 'Monday' },
            AbbreviatedForecast: { IconCode: { Code: '05' } },
            TextSummary: 'Clearing skies.',
          },
        ]}
      />,
    );

    expect(markup).not.toContain('forecast-temp-text');
    expect(markup).not.toContain('NaN');
  });
});
