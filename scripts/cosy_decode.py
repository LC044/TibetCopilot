"""Single-request CUDA graph for CosyVoice2's Qwen2 speech decoder."""

import torch


@torch.inference_mode()
def install_fast_decode(lm):
    from transformers import StaticCache

    # CosyVoice2Runtime serializes synthesis, so one reusable KV cache is sufficient.
    native = lm.inference_wrapper
    backbone = lm.llm.model.model
    weight = lm.speech_embedding.weight
    capacity = 2048
    device = weight.device
    cache = StaticCache(config=backbone.config, max_batch_size=1, max_cache_len=capacity,
                        device=device, dtype=torch.float16)
    token = weight.new_zeros((1, 1, weight.size(1)))
    position = torch.zeros(1, device=device, dtype=torch.long)
    positions = torch.arange(capacity, device=device)

    def scores(x, pos):
        # Only speech logits are consumed. Skip the text vocabulary projection.
        hidden = backbone(inputs_embeds=x, past_key_values=cache, cache_position=pos,
                          use_cache=True, return_dict=True).last_hidden_state
        return lm.llm_decoder(hidden[:, -1]).log_softmax(dim=-1)[0]

    # Keep linear weights resident in the same precision used by autocast.
    for layer in backbone.modules():
        if isinstance(layer, torch.nn.Linear):
            layer.half()
    stream = torch.cuda.Stream()
    stream.wait_stream(torch.cuda.current_stream())
    # Cached casts may be freed on leaving autocast, invalidating captured pointers.
    with torch.cuda.stream(stream), torch.cuda.amp.autocast(cache_enabled=False):
        for _ in range(3):
            scores(token, position)
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph, stream=stream):
            logits = scores(token, position)
    stream.synchronize()
    # Check replay outside the capture context with a nonzero cache offset.
    with torch.cuda.amp.autocast():
        scores(weight[:3].unsqueeze(0), positions[:3])
        position.fill_(3)
        token.copy_(weight[3].view_as(token))
        expected = scores(token, position)
        graph.replay()
        torch.testing.assert_close(logits, expected, atol=0.01, rtol=0.001)
    torch.set_num_threads(1)  # Small CPU sampling tensors don't need a thread pool.

    @torch.inference_mode()
    def decode(lm_input, sampling, min_len, max_len, uuid):
        size = lm_input.shape[1]
        if size + max_len > capacity or lm_input.shape[0] != 1:
            yield from native(lm_input, sampling, min_len, max_len, uuid)
            return
        cache.reset()
        history = []
        for i in range(max_len):
            if i == 0:
                current = scores(lm_input, positions[:size])
            else:
                token.copy_(weight[history[-1]].view_as(token))
                position.fill_(size + i - 1)
                graph.replay()
                current = logits
            # RAS loops over individual probabilities. Transfer once per step.
            idx = lm.sampling_ids(current.cpu(), history, sampling, ignore_eos=i < min_len)
            if idx in lm.stop_token_ids:
                break
            yield idx
            history.append(idx)

    lm.inference_wrapper = decode

