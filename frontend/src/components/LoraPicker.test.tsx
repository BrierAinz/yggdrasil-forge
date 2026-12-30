import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import LoraPicker from './LoraPicker';
import type { CompatibleBucket } from '../api';

const BUCKET: CompatibleBucket = {
  compatible: [{ name: 'sdxl-detail-lora', kind: 'lora', quantization: 'fp16', vram_min_gb: 4 }],
  sin_clasificar: [{ name: 'mystery-lora', kind: 'lora', quantization: 'fp16', vram_min_gb: 4 }],
};

describe('LoraPicker', () => {
  it('muestra mensaje vacío cuando no hay bucket', () => {
    render(<LoraPicker bucket={null} selected={[]} onChange={() => {}} />);
    expect(screen.getByText(/No hay LoRAs compatibles con esta familia/i)).toBeInTheDocument();
  });

  it('separa compatibles de sin clasificar', () => {
    render(<LoraPicker bucket={BUCKET} selected={[]} onChange={() => {}} />);
    expect(screen.getByText('Compatibles')).toBeInTheDocument();
    expect(screen.getByText(/sin clasificar/i)).toBeInTheDocument();
    expect(screen.getByText('sdxl-detail-lora')).toBeInTheDocument();
    expect(screen.getByText('mystery-lora')).toBeInTheDocument();
  });

  it('toggle agrega y quita el LoRA con strength por defecto 1.0', () => {
    const onChange = vi.fn();
    render(<LoraPicker bucket={BUCKET} selected={[]} onChange={onChange} />);
    const checkbox = screen.getByRole('checkbox', { name: /sdxl-detail-lora/i });
    fireEvent.click(checkbox);
    expect(onChange).toHaveBeenCalledWith([{ name: 'sdxl-detail-lora', strength: 1.0 }]);
  });
});
