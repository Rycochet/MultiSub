"""Makes the matcher's model files from LaBSE: python prepare.py <onnx/model.onnx of it> <output folder>
The Dockerfile does this. The word list goes apart, so it doesn't fill the graphics card."""
import os
import sys

import onnx
from onnx import TensorProto, helper, numpy_helper
from onnxruntime.transformers import optimizer

whole, out = sys.argv[1:]
os.makedirs(out, exist_ok=True)
file = lambda name: os.path.join(out, name)

# The layers get the words' vectors instead of looking them up
m = onnx.load(whole)
g = m.graph
look = next(n for n in g.node if n.op_type == 'Gather' and n.input[0] == 'embeddings.word_embeddings.weight')
for n in g.node:
    for k, i in enumerate(n.input):
        if i == look.output[0]:
            n.input[k] = 'words'
g.node.remove(look)
words = next(i for i in g.initializer if i.name == 'embeddings.word_embeddings.weight')
numpy_helper.to_array(words).astype('<f4').tofile(file('words.bin'))
g.initializer.remove(words)
g.input.append(helper.make_tensor_value_info('words', TensorProto.FLOAT, ['batch_size', 'sequence_length', 768]))
# Only each text's first vector is needed
last = g.output[0].name
g.initializer.append(helper.make_tensor('first_index', TensorProto.INT64, [], [0]))
g.node.append(helper.make_node('Gather', [last, 'first_index'], ['first'], axis=1))
del g.output[:]
g.output.append(helper.make_tensor_value_info('first', TensorProto.FLOAT, ['batch_size', 768]))
onnx.checker.check_model(m)
onnx.save(m, file('layers.tmp'))
o = optimizer.optimize_model(file('layers.tmp'), model_type='bert', num_heads=12, hidden_size=768, opt_level=0)
assert o.get_fused_operator_statistics()['Attention'] == 12
o.save_model_to_file(file('layers-32.onnx'))
o.convert_float_to_float16(keep_io_types=True)
o.save_model_to_file(file('layers-16.onnx'))
os.remove(file('layers.tmp'))
