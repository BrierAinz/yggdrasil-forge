import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import AdvancedSettings, { CFG_PRESETS, STEPS_PRESETS, SAMPLERS, SCHEDULERS } from './AdvancedSettings';

const noop = () => {};

describe('AdvancedSettings', () => {
  it('renderiza todos los samplers y schedulers y el placeholder por defecto', () => {
    render(
      <AdvancedSettings
        sampler=""
        onSamplerChange={noop}
        scheduler=""
        onSchedulerChange={noop}
        clipSkip=""
        onClipSkipChange={noop}
        cfg={7}
        onCfgPreset={noop}
        steps={30}
        onStepsPreset={noop}
      />
    );
    expect(screen.getAllByText('(por defecto)')).toHaveLength(2);
    SAMPLERS.forEach((s) => expect(screen.getByRole('option', { name: s })).toBeInTheDocument());
    SCHEDULERS.forEach((s) => expect(screen.getByRole('option', { name: s })).toBeInTheDocument());
  });

  it('presets de CFG setean el valor del slider', () => {
    const onCfgPreset = vi.fn();
    render(
      <AdvancedSettings
        sampler=""
        onSamplerChange={noop}
        scheduler=""
        onSchedulerChange={noop}
        clipSkip=""
        onClipSkipChange={noop}
        cfg={7}
        onCfgPreset={onCfgPreset}
        steps={30}
        onStepsPreset={noop}
      />
    );
    CFG_PRESETS.forEach((p) => {
      fireEvent.click(screen.getByRole('button', { name: new RegExp(`${p.label}=${p.value}`, 'i') }));
    });
    expect(onCfgPreset).toHaveBeenCalledTimes(CFG_PRESETS.length);
    const calls = onCfgPreset.mock.calls.map((c) => c[0]);
    expect(calls).toEqual(CFG_PRESETS.map((p) => p.value));
  });

  it('presets de Pasos setean el valor del slider', () => {
    const onStepsPreset = vi.fn();
    render(
      <AdvancedSettings
        sampler=""
        onSamplerChange={noop}
        scheduler=""
        onSchedulerChange={noop}
        clipSkip=""
        onClipSkipChange={noop}
        cfg={7}
        onCfgPreset={noop}
        steps={30}
        onStepsPreset={onStepsPreset}
      />
    );
    STEPS_PRESETS.forEach((p) => {
      fireEvent.click(screen.getByRole('button', { name: new RegExp(`${p.label}=${p.value}`, 'i') }));
    });
    expect(onStepsPreset).toHaveBeenCalledTimes(STEPS_PRESETS.length);
    const calls = onStepsPreset.mock.calls.map((c) => c[0]);
    expect(calls).toEqual(STEPS_PRESETS.map((p) => p.value));
  });

  it('CLIP Skip input respeta 1..12 y permite vacío', () => {
    const onClipSkipChange = vi.fn();
    render(
      <AdvancedSettings
        sampler=""
        onSamplerChange={noop}
        scheduler=""
        onSchedulerChange={noop}
        clipSkip=""
        onClipSkipChange={onClipSkipChange}
        cfg={7}
        onCfgPreset={noop}
        steps={30}
        onStepsPreset={noop}
      />
    );
    const input = screen.getByLabelText(/CLIP Skip/i) as HTMLInputElement;
    expect(input.min).toBe('1');
    expect(input.max).toBe('12');
    fireEvent.change(input, { target: { value: '4' } });
    expect(onClipSkipChange).toHaveBeenCalledWith('4');
  });
});
